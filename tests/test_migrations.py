"""Tests that a version 1 database survives the upgrade intact."""

from __future__ import annotations

import sqlite3
from typing import Any

import pytest

from flyconomy import database as database_module
from flyconomy import economy
from flyconomy.database import Database
from tests.conftest import ALICE, BOB, make_v1_database


async def test_a_version_1_database_keeps_every_balance(db_path):
    make_v1_database(
        db_path,
        [
            (250, 9_000, 3, 2, ALICE),
            (0, 1_000, 0, 0, BOB),
        ],
    )

    database = await Database.connect(db_path)
    try:
        alice = await database.get_account(ALICE)
        assert (alice.wallet, alice.bank, alice.crypto, alice.miner) == (250, 9_000, 3, 2)

        bob = await database.get_account(BOB)
        assert (bob.wallet, bob.bank, bob.crypto, bob.miner) == (0, 1_000, 0, 0)
    finally:
        await database.close()


async def test_the_bank_table_keeps_its_original_columns(db_path):
    make_v1_database(db_path, [(1, 2, 3, 4, ALICE)])
    database = await Database.connect(db_path)
    await database.close()

    connection = sqlite3.connect(db_path)
    try:
        columns = [row[1] for row in connection.execute("PRAGMA table_info(bank)")]
    finally:
        connection.close()

    assert columns == ["wallet", "bank", "crypto", "miner", "user"]


async def test_a_version_1_database_gains_undefended_wallets(db_path):
    # Security lives in its own table, so an upgraded database has no rows in
    # it at all. Every inherited account must still read as level 0 rather
    # than as a missing value.
    make_v1_database(db_path, [(250, 9_000, 3, 2, ALICE)])

    database = await Database.connect(db_path)
    try:
        assert (await database.get_account(ALICE)).security == 0
        assert (await database.get_account(BOB)).security == 0
    finally:
        await database.close()


async def test_a_version_1_database_gains_an_empty_guide_table(db_path):
    # Migration 8 writes no rows: a database that predates the guide has
    # published nothing, which is exactly what an empty table means.
    make_v1_database(db_path, [(500, 9_000, 2, 3, ALICE)])

    database = await Database.connect(db_path)
    try:
        account = await database.get_account(ALICE)
        posts = await database.guide_posts()
    finally:
        await database.close()

    assert posts == ()
    assert (account.wallet, account.bank, account.crypto, account.miner) == (500, 9_000, 2, 3)


async def test_a_version_1_database_gains_an_empty_reset_history(db_path):
    # Migration 9 writes no rows: every inherited member holds no chain of
    # resets, and so is seeded the full starting bank by their next one.
    make_v1_database(db_path, [(400, 12_000, 1, 2, ALICE)])

    database = await Database.connect(db_path)
    try:
        outcome = await database.reset_account(ALICE, now=0.0)
    finally:
        await database.close()

    assert outcome.seed == economy.STARTING_BANK


async def test_published_guide_messages_survive_a_reopen(db_path):
    # The bot edits messages it posted before the last restart, so the rows
    # tracking them have to outlive the process that wrote them.
    make_v1_database(db_path, [])
    database = await Database.connect(db_path)
    try:
        await database.record_guide_post(
            database_module.GuidePost(position=0, channel_id=42, message_id=99, checksum="abc")
        )
    finally:
        await database.close()

    database = await Database.connect(db_path)
    try:
        posts = await database.guide_posts()
    finally:
        await database.close()

    assert len(posts) == 1
    assert (posts[0].message_id, posts[0].checksum) == (99, "abc")


async def test_coins_already_held_count_as_bought_at_the_upgrade(db_path):
    # What they really cost was never kept, and zero would call it all profit.
    make_v1_database(db_path, [(0, 0, 3, 0, ALICE)])
    database = await Database.connect(db_path)
    try:
        account = await database.get_account(ALICE)
    finally:
        await database.close()

    assert account.crypto == 3
    assert account.flx_basis == 3 * account.flx_price
    assert account.flx_unrealized == 0


async def test_migrating_records_the_schema_version(db_path):
    make_v1_database(db_path, [])
    database = await Database.connect(db_path)
    await database.close()

    connection = sqlite3.connect(db_path)
    try:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
    finally:
        connection.close()

    assert version == database_module.SCHEMA_VERSION


async def test_a_crash_mid_merge_loses_nobody(db_path, monkeypatch):
    # Migration 2 deletes a member's duplicate rows before inserting the
    # merged one; the process dying between the two must not lose them.
    make_v1_database(db_path, [(100, 1_000, 0, 0, ALICE), (50, 500, 2, 1, ALICE)])
    merge = database_module._MIGRATIONS[2]

    class _KilledBeforeInsert:
        def __init__(self, db: Any) -> None:
            self._db = db

        def __getattr__(self, name: str) -> Any:
            return getattr(self._db, name)

        def execute(self, sql: str, *args: Any) -> Any:
            if sql.startswith("INSERT INTO bank"):
                raise KeyboardInterrupt
            return self._db.execute(sql, *args)

    async def crashing(db: Any) -> None:
        await merge(_KilledBeforeInsert(db))  # type: ignore[arg-type]

    monkeypatch.setitem(database_module._MIGRATIONS, 2, crashing)
    with pytest.raises(KeyboardInterrupt):
        await Database.connect(db_path)
    monkeypatch.undo()

    database = await Database.connect(db_path)
    try:
        alice = await database.get_account(ALICE)
        assert (alice.wallet, alice.bank, alice.crypto, alice.miner) == (150, 1_500, 2, 1)
    finally:
        await database.close()


async def test_migrating_is_idempotent(db_path):
    make_v1_database(db_path, [(250, 9_000, 3, 2, ALICE)])

    for _ in range(3):
        database = await Database.connect(db_path)
        try:
            await database.migrate()
            account = await database.get_account(ALICE)
        finally:
            await database.close()
        assert account.bank == 9_000


async def test_duplicate_rows_are_merged_rather_than_dropped(db_path):
    # Version 1 could insert a second row for one member, because nothing
    # enforced uniqueness on the user column.
    make_v1_database(
        db_path,
        [
            (100, 1_000, 1, 3, ALICE),
            (50, 500, 2, 1, ALICE),
        ],
    )

    database = await Database.connect(db_path)
    try:
        account = await database.get_account(ALICE)
    finally:
        await database.close()

    assert account.wallet == 150
    assert account.bank == 1_500
    assert account.crypto == 3
    assert account.miner == 3


async def test_the_unique_index_prevents_new_duplicates(db_path):
    make_v1_database(db_path, [(0, 1_000, 0, 0, ALICE)])
    database = await Database.connect(db_path)
    try:
        await database.ensure_account(ALICE)
        await database.ensure_account(ALICE)
    finally:
        await database.close()

    connection = sqlite3.connect(db_path)
    try:
        count = connection.execute("SELECT COUNT(*) FROM bank WHERE user = ?", (ALICE,)).fetchone()[
            0
        ]
    finally:
        connection.close()

    assert count == 1


async def test_null_balances_are_normalized_to_zero(db_path):
    connection = sqlite3.connect(db_path)
    try:
        connection.execute(
            "CREATE TABLE bank(wallet INTEGER, bank INTEGER, crypto INTEGER, "
            "miner INTEGER, user INTEGER)"
        )
        connection.execute("INSERT INTO bank VALUES (NULL, NULL, NULL, NULL, ?)", (ALICE,))
        connection.commit()
    finally:
        connection.close()

    database = await Database.connect(db_path)
    try:
        account = await database.get_account(ALICE)
    finally:
        await database.close()

    assert (account.wallet, account.bank, account.crypto, account.miner) == (0, 0, 0, 0)


async def test_a_newer_schema_is_refused(db_path):
    make_v1_database(db_path, [])
    connection = sqlite3.connect(db_path)
    try:
        connection.execute(f"PRAGMA user_version = {database_module.SCHEMA_VERSION + 1}")
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(RuntimeError, match="newer than this build"):
        await Database.connect(db_path)


async def test_a_fresh_database_is_created_at_the_current_version(db_path):
    database = await Database.connect(db_path)
    await database.close()

    connection = sqlite3.connect(db_path)
    try:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        indexes = [row[1] for row in connection.execute("PRAGMA index_list(bank)")]
    finally:
        connection.close()

    assert version == database_module.SCHEMA_VERSION
    assert "idx_bank_user" in indexes


async def test_a_version_1_database_gets_the_market_seeded_at_the_base_price(db_path):
    make_v1_database(db_path, [(0, 1_000, 0, 0, ALICE)])

    database = await Database.connect(db_path)
    try:
        price = await database.get_flx_price()
    finally:
        await database.close()

    assert price == economy.FLX_PRICE


async def test_the_market_migration_is_idempotent(db_path):
    make_v1_database(db_path, [])

    for _ in range(3):
        database = await Database.connect(db_path)
        try:
            await database.migrate()
            price = await database.get_flx_price()
        finally:
            await database.close()
        assert price == economy.FLX_PRICE


async def test_a_version_1_database_gets_a_calm_market_and_an_empty_buy_ledger(db_path):
    make_v1_database(db_path, [(0, 1_000, 0, 0, ALICE)])

    database = await Database.connect(db_path)
    try:
        state = await database.get_market()
        bought = await database.coins_bought_today("2026-01-01", ALICE)
    finally:
        await database.close()

    # An upgrade mid-season must not start anybody's day partway through, and
    # must not resume a run that never happened.
    assert state == economy.MarketState(price=economy.FLX_PRICE)
    assert bought == 0


async def test_the_regime_migration_is_idempotent(db_path):
    # SQLite has no ADD COLUMN IF NOT EXISTS, so re-running this one is the
    # case most likely to break a partly upgraded database.
    make_v1_database(db_path, [(0, 1_000, 0, 0, ALICE)])

    for _ in range(3):
        database = await Database.connect(db_path)
        try:
            await database.migrate()
            await database.set_market(
                economy.MarketState(price=12_000, regime="bull", ticks_left=4)
            )
            state = await database.get_market()
        finally:
            await database.close()
        assert state.regime == "bull"


async def test_the_market_regime_survives_a_reopen(db_path):
    make_v1_database(db_path, [])

    database = await Database.connect(db_path)
    try:
        await database.set_market(economy.MarketState(price=7_000, regime="bear", ticks_left=9))
    finally:
        await database.close()

    database = await Database.connect(db_path)
    try:
        state = await database.get_market()
    finally:
        await database.close()

    # A restart mid-run must resume the run rather than silently calm the
    # market, or a bot that crashes often would never finish one.
    assert state == economy.MarketState(price=7_000, regime="bear", ticks_left=9)
