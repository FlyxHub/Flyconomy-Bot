"""Tests for closing a season: the archive, the wipe, and how the owner runs it."""

from __future__ import annotations

import asyncio
import datetime
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from discord.ext import commands

from flyconomy import economy
from flyconomy.bot import OWNER_DM, FlyconomyBot, SeasonClose
from flyconomy.cogs.admin import Admin
from flyconomy.config import Settings
from flyconomy.database import SEASON_TABLES, Database
from tests.conftest import ALICE, BOB, CAROL
from tests.test_admin_and_startup import FakeAdminBot
from tests.test_cog_behavior import FakeContext, FakeUser

#: Tables that outlive a season, and why each may.
KEPT_TABLES = {
    "achievements",  # Badges are kept for good.
    "career",  # So are the stats behind them.
    "tournament_results",  # Records, holding no money still owed.
    "daily_payouts",  # Clearing it would let today's interest be paid twice.
    "price_history",  # The graphs start at the close instead.
    "balance_history",
    "guide",  # Losing it would repost the guide beside the old copy.
    "lottery",  # One row each: the pot and the price are reset in place.
    "market",
    "jackpot",
    "seasons",
    "season_standings",
    "titles",  # Worn from badges and trophies, which are kept.
}

SEASON = 2026
NOW = 1_800_000_000.0


async def rows(db: Database, query: str) -> list[tuple[object, ...]]:
    async with db._reader.execute(query) as cursor:
        return [tuple(row) for row in await cursor.fetchall()]


async def close(db: Database) -> int:
    return await db.close_season(SEASON, NOW)


class TestCloseSeason:
    async def test_every_table_is_either_wiped_or_kept_on_purpose(self, db):
        tables = {
            name
            for (name,) in await rows(db, "SELECT name FROM sqlite_master WHERE type = 'table'")
            if not str(name).startswith("sqlite_")
        }
        assert tables == set(SEASON_TABLES) | KEPT_TABLES
        assert not set(SEASON_TABLES) & KEPT_TABLES

    async def test_money_in_play_is_ranked_with_its_owner_and_none_survives(self, db):
        """One of every kind of open stake, so nothing of 2026 reaches 2027."""
        for user in (ALICE, BOB):
            await db.add_bank(user, 1_000_000)
            await db.add_wallet(user, 10_000)
        await db.add_crypto(ALICE, 3)
        await db.buy_security_upgrade(ALICE)
        before = {u: (await db.get_account(u)).net_worth for u in (ALICE, BOB)}

        await db.hold_wager(ALICE, 100)
        await db.hold_wager(ALICE, 50)
        await db.enter_jackpot(ALICE, 200)
        await db.open_escrow("tictactoe", ALICE, BOB, 300)
        await db.join_tournament(BOB, "2026-W53", NOW)
        await db.post_bounty(ALICE, BOB, 1_000)
        await db.enter_lottery(BOB, 10_000)

        assert await close(db) == 2

        standings = {e.user_id: e.amount for e in await db.season_standings(SEASON)}
        price = economy.FLX_PRICE
        assert standings[ALICE] == before[ALICE] - economy.bounty_fee(1_000)
        assert standings[BOB] == before[BOB] - 10_000  # The ticket went into the pot.
        assert list(standings) == [ALICE, BOB]

        for table in SEASON_TABLES:
            assert await rows(db, f"SELECT * FROM {table}") == [], table  # noqa: S608
        assert (await db.lottery_state()).pot == 0
        assert (await db.get_market()) == economy.MarketState(price=price)
        fresh = await db.get_account(ALICE)
        assert (fresh.net_worth, fresh.miner, fresh.security) == (economy.STARTING_BANK, 0, 0)

    async def test_the_archive_values_coins_at_the_final_price(self, db):
        await db.add_crypto(ALICE, 2)
        await db.set_market(economy.MarketState(price=15_000, regime="bull", ticks_left=9))
        await close(db)

        [entry] = await db.season_standings(SEASON)
        assert entry.amount == economy.STARTING_BANK + 30_000
        assert (await db.get_market()).regime == "calm"

    async def test_badges_and_career_survive(self, db):
        await db.ensure_account(ALICE)
        await db.record_house_play(ALICE, 100, 0)
        await db.claim_achievements(ALICE, NOW)
        badges = await db.earned_achievements(ALICE)
        assert badges
        await close(db)

        assert await db.earned_achievements(ALICE) == badges
        assert (await db.career(ALICE))["plays"] == 1

    async def test_interest_already_paid_today_is_not_paid_again(self, db):
        await db.ensure_account(ALICE)
        await db.pay_daily_interest("2027-01-01", 10_000)
        await close(db)
        await db.ensure_account(ALICE)
        assert await db.pay_daily_interest("2027-01-01", 10_000) is None

    async def test_the_graphs_start_at_the_close(self, db):
        await db.ensure_account(ALICE)
        await db.record_history(int(NOW) - 7_200, 9_000)
        await close(db)
        assert await db.price_history(0) == []
        assert await db.net_worth_history(0) == []
        assert await db.supply_history(0) == []

        await db.ensure_account(BOB)
        await db.record_history(int(NOW) + 300, 10_100)
        assert await db.price_history(0) == [(int(NOW) + 300, 10_100)]
        assert [p.user_id for p in await db.net_worth_history(0)] == [BOB]
        assert len(await db.supply_history(0)) == 1

    async def test_a_season_closes_only_once(self, db):
        await close(db)
        await db.add_bank(ALICE, 5)
        with pytest.raises(ValueError, match="already closed"):
            await db.close_season(SEASON, NOW)
        assert (await db.get_account(ALICE)).bank == economy.STARTING_BANK + 5
        assert not await db.request_season_close(SEASON, 1)

    async def test_a_purge_reaches_the_archive(self, db):
        for user in (ALICE, BOB):
            await db.get_account(user)
        await close(db)
        await db.purge_user(ALICE)
        assert [e.user_id for e in await db.season_standings(SEASON)] == [BOB]


@pytest.mark.parametrize(
    ("today", "season"),
    [
        (datetime.date(2026, 12, 31), 2026),
        (datetime.date(2027, 1, 1), 2026),
        (datetime.date(2027, 1, 31), 2026),
        (datetime.date(2027, 12, 31), 2027),
        (datetime.date(2028, 1, 1), 2027),
    ],
)
def test_either_side_of_new_year_closes_the_same_season(today, season):
    assert economy.closing_season(today) == season


@pytest.fixture
def on(monkeypatch):
    """Set the clock the bot reads."""

    def pin(moment: datetime.datetime) -> None:
        class Clock(datetime.datetime):
            @classmethod
            def now(cls, tz=None):
                return moment.replace(tzinfo=tz or datetime.UTC)

        fake = SimpleNamespace(datetime=Clock)
        monkeypatch.setattr("flyconomy.bot.datetime", fake)

    pin(datetime.datetime(2027, 1, 1, tzinfo=datetime.UTC))
    return pin


class TestStartup:
    """The half that runs in ``setup_hook``, before any cog has loaded."""

    @pytest.fixture
    async def bot(self, db, db_path) -> FlyconomyBot:
        bot = FlyconomyBot(Settings(discord_token="placeholder", database_path=db_path))
        bot.db = db
        return bot

    async def test_an_ordinary_start_closes_nothing(self, bot, db, db_path, on):
        on(datetime.datetime(2026, 6, 1, tzinfo=datetime.UTC))
        await db.ensure_account(ALICE)
        assert await bot._close_pending_season() is None
        assert await db.find_account(ALICE) is not None
        assert list(db_path.parent.glob("season-*")) == []

    async def test_the_backup_holds_the_season_as_it_was(self, bot, db, db_path):
        await db.add_bank(ALICE, 500)
        await db.request_season_close(SEASON, 42)

        done = await bot._close_pending_season()

        assert (done.season, done.channel_id, done.accounts) == (SEASON, 42, 1)
        assert await db.find_account(ALICE) is None
        backup = sqlite3.connect(db_path.with_name(done.backup))
        try:
            saved = backup.execute("SELECT bank FROM bank WHERE user = ?", (ALICE,)).fetchall()
            requests = backup.execute("SELECT * FROM seasons").fetchall()
        finally:
            backup.close()
        assert saved == [(economy.STARTING_BANK + 500,)]
        # Or restoring it would wipe the season again on the next start.
        assert requests == []
        assert await bot._close_pending_season() is None

    async def test_no_backup_means_no_wipe(self, bot, db, monkeypatch):
        await db.add_bank(ALICE, 500)
        await db.request_season_close(SEASON, 42)

        async def fail(_path: Path) -> None:
            raise sqlite3.OperationalError("disk full")

        monkeypatch.setattr(db, "back_up", fail)
        done = await bot._close_pending_season()

        assert done.accounts is None
        assert (await db.get_account(ALICE)).bank == economy.STARTING_BANK + 500
        # The request is dropped, so the owner can simply ask again.
        assert await db.request_season_close(SEASON, 42)

    async def test_the_last_draw_counts_towards_the_standings(self, bot, db):
        for user in (ALICE, BOB):
            await db.add_bank(user, 50_000)
        await db.enter_lottery(BOB, 10_000)
        await db.request_season_close(SEASON, 42)

        done = await bot._close_pending_season()

        assert done.drawn == (BOB, 10_000, 1)
        standings = {e.user_id: e.amount for e in await db.season_standings(SEASON)}
        assert standings[BOB] == standings[ALICE]

    async def test_a_failed_wipe_leaves_the_season_whole(self, bot, db, monkeypatch):
        await db.add_bank(ALICE, 500)
        await db.request_season_close(SEASON, 42)
        monkeypatch.setattr("flyconomy.database.SEASON_TABLES", (*SEASON_TABLES, "no_such_table"))

        assert (await bot._close_pending_season()).accounts is None
        assert (await db.get_account(ALICE)).bank == economy.STARTING_BANK + 500
        assert await db.season_standings(SEASON) == []


class FakeChannel:
    def __init__(self) -> None:
        self.sent: list[tuple[Any, Any]] = []

    async def send(self, content=None, *, embed=None) -> None:
        self.sent.append((content, embed))


class TestCommand:
    @pytest.fixture
    def ctx(self):
        ctx: Any = FakeContext(author=FakeUser(id=ALICE))
        ctx.channel = SimpleNamespace(id=42)
        return ctx

    @pytest.fixture
    def cog(self, db, monkeypatch):
        monkeypatch.setattr(economy, "closing_season", lambda _today: SEASON)
        bot: Any = FakeAdminBot(
            db, Settings(discord_token="placeholder", lottery_announce_channel_id=7)
        )
        bot.closed = False
        bot.season_close = None

        async def shut_down() -> None:
            bot.closed = True

        bot.close = shut_down
        return Admin(bot)

    async def test_bare_it_only_describes(self, cog, ctx, db):
        await db.ensure_account(ALICE)
        await cog.close_season.callback(cog, ctx)
        assert f"closeseason {SEASON}" in ctx.last
        assert await db.take_season_close() is None

    async def test_the_wrong_year_is_refused(self, cog, ctx, db):
        with pytest.raises(commands.BadArgument):
            await cog.close_season.callback(cog, ctx, SEASON + 1)
        assert await db.take_season_close() is None

    async def test_naming_the_season_restarts_to_close_it(self, cog, ctx, db):
        await db.ensure_account(CAROL)
        await cog.close_season.callback(cog, ctx, SEASON)
        await cog._restart
        assert cog.bot.closed

        # Still intact until the restart, and a second go is refused.
        assert await db.find_account(CAROL) is not None
        await cog.close_season.callback(cog, ctx, SEASON)
        assert "already closed" in ctx.last
        pending = await db.take_season_close()
        assert (pending.season, pending.channel_id) == (SEASON, 42)

    async def test_the_result_is_reported_once(self, cog, db, monkeypatch):
        await db.get_account(BOB)
        await close(db)
        channels = {42: FakeChannel(), 7: FakeChannel()}

        async def resolve(channel_id: int) -> FakeChannel:
            return channels[channel_id]

        monkeypatch.setattr(cog, "resolve_channel", resolve)
        cog.bot.season_close = SeasonClose(SEASON, 42, 1, "season-2026.db")
        await cog.on_ready()
        await cog.on_ready()

        [(told, _)] = channels[42].sent
        assert "season-2026.db" in told
        [(_, embed)] = channels[7].sent
        assert str(BOB) in embed.description

    async def test_a_failure_is_told_to_the_owner_only(self, cog, monkeypatch):
        channels = {42: FakeChannel(), 7: FakeChannel()}

        async def resolve(channel_id: int) -> FakeChannel:
            return channels[channel_id]

        monkeypatch.setattr(cog, "resolve_channel", resolve)
        cog.bot.season_close = SeasonClose(SEASON, 42, None, "season-2026.db")
        await cog.on_ready()

        assert "Nothing was wiped" in channels[42].sent[0][0]
        assert channels[7].sent == []


class TestNewYear:
    """The close nobody types."""

    @pytest.fixture
    async def bot(self, db, db_path, on) -> FlyconomyBot:
        bot = FlyconomyBot(Settings(discord_token="placeholder", database_path=db_path))
        bot.db = db
        return bot

    async def test_a_start_on_new_years_day_closes_the_season(self, bot, db):
        await db.add_bank(ALICE, 500)
        done = await bot._close_pending_season()
        assert (done.season, done.channel_id, done.accounts) == (SEASON, OWNER_DM, 1)
        # Once: the next start that day leaves the new season alone.
        await db.add_bank(ALICE, 5)
        assert await bot._close_pending_season() is None
        assert (await db.get_account(ALICE)).bank == economy.STARTING_BANK + 5

    @pytest.mark.parametrize(
        "moment", ["2026-12-31T23:59:59", "2027-01-02", "2027-01-31", "2027-06-01"]
    )
    async def test_no_other_day_closes_anything(self, bot, db, on, moment):
        on(datetime.datetime.fromisoformat(moment))
        await db.ensure_account(ALICE)
        assert await bot._close_pending_season() is None
        assert await db.find_account(ALICE) is not None

    async def test_a_brand_new_bot_has_nothing_to_close(self, bot):
        assert await bot.new_year_close() is None

    async def test_it_can_be_turned_off(self, bot, db):
        bot.settings = Settings(discord_token="placeholder", season_auto_close=False)
        await db.ensure_account(ALICE)
        assert await bot.new_year_close() is None

    @pytest.fixture
    def cog(self, db):
        fake: Any = FakeAdminBot(db, Settings(discord_token="placeholder"))
        fake.closed = 0

        async def shut_down() -> None:
            fake.closed += 1

        fake.close = shut_down
        return Admin(fake)

    @pytest.mark.parametrize("season", [SEASON, None])
    async def test_midnight_restarts_the_bot_only_when_a_season_is_over(self, cog, season):
        async def new_year_close() -> Any:
            return season

        cog.bot.new_year_close = new_year_close
        await cog.season_loop.coro(cog)
        await asyncio.sleep(0)
        assert cog.bot.closed == (season is not None)

    async def test_the_timer_is_set_just_past_midnight(self, cog):
        await cog.cog_load()
        try:
            await asyncio.sleep(0.01)
            assert cog.season_loop.next_iteration.time() == datetime.time(0, 0, 1)
            assert str(cog.season_loop.next_iteration.tzinfo) == "America/Chicago"
        finally:
            await cog.cog_unload()

    async def test_the_owner_is_told_in_a_dm_and_the_draw_is_announced(self, cog, db):
        owner = FakeChannel()
        announced = []

        async def info() -> SimpleNamespace:
            return SimpleNamespace(team=None, owner=SimpleNamespace(id=ALICE))

        async def fetch_user(user_id: int) -> FakeChannel:
            assert user_id == ALICE
            return owner

        async def announce(*drawn: int) -> None:
            announced.append(drawn)

        cog.bot.application_info, cog.bot.fetch_user = info, fetch_user
        cog.bot._cogs["Lottery"] = SimpleNamespace(_announce_winner=announce)
        cog.bot.season_close = SeasonClose(SEASON, OWNER_DM, 1, "season-2026.db", (BOB, 10_000, 3))
        await cog.on_ready()
        assert "season-2026.db" in owner.sent[0][0]
        assert announced == [(BOB, 10_000, 3)]
