"""Persistence layer.

The bot stores every member's balances in a single SQLite table named ``bank``.
That table, including its column names and order, is inherited from version 1 of
the bot and is preserved exactly so an existing ``bot.db`` keeps working. Schema
changes are applied as numbered migrations tracked in SQLite's built-in
``user_version`` pragma.

All balance changes are expressed as relative SQL updates (``SET wallet = wallet
+ ?``) rather than a read in Python followed by a write. This makes each change
atomic, so two commands running concurrently for the same member cannot lose an
update the way the original read-modify-write helpers could.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import sqlite3
import time
from collections import deque
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Self

import aiosqlite

from flyconomy import achievements, economy, jackpot, tournament
from flyconomy.errors import DailyBuyLimitError, InsufficientFundsError

log = logging.getLogger(__name__)

#: Schema version this build expects. Bump it and add a migration below.
SCHEMA_VERSION: Final = 19

#: Balance columns that may be adjusted. Values are interpolated into SQL, so
#: every caller is checked against this set first.
_BALANCE_COLUMNS: Final[frozenset[str]] = frozenset({"wallet", "bank", "crypto"})

#: Cash columns that money can be moved between.
_CASH_COLUMNS: Final[frozenset[str]] = frozenset({"wallet", "bank"})

#: How far apart balance snapshots are kept, in seconds. An hour, less one
#: market tick's worth of slack: ticks drift by a fraction of a second, and an
#: exact hour would let that drift push every snapshot one tick later.
_BALANCE_SNAPSHOT_SECONDS: Final = 60 * 60 - economy.FLX_TICK_MINUTES * 60 // 2

#: Tables :meth:`Database.close_season` empties. Anything left out survives
#: into the next season, so ``tests/test_season_close.py`` makes a new table
#: choose a side: money carried over would dwarf a fresh $1,000 start.
SEASON_TABLES: Final[tuple[str, ...]] = (
    "bank",
    "security",
    "resets",
    "flx_purchases",
    "flx_basis",
    "wagers",
    "escrow",
    "jackpot_entries",
    "lottery_entries",
    "tournament_entries",
    "bounties",
)

#: When the running season began: the moment the last one closed. The graphs
#: start here, so a new season is not drawn against the old one's fortunes.
_SEASON_START: Final = "(SELECT COALESCE(MAX(closed), 0) FROM seasons)"

#: Which balance snapshots a chart reads: the last in each stretch of a given
#: length since a given time. Takes ``(since, every)``.
_SNAPSHOTS: Final = (
    "b.at IN (SELECT MAX(at) FROM balance_history "  # noqa: S608 - only _SEASON_START
    f"WHERE at >= MAX(?, {_SEASON_START}) GROUP BY at / ?)"
)


@dataclass(frozen=True, slots=True)
class Account:
    """A member's balances.

    Attributes:
        user_id: The member's Discord snowflake.
        wallet: Undeposited cash, which other members can steal with ``rob``.
        bank: Deposited cash, which is safe from theft.
        crypto: Flyxcoin held.
        miner: Miner level, where ``0`` means the member owns no miner.
        security: Wallet security level, where ``0`` means the wallet is
            undefended. Higher levels lower the odds a ``rob`` against it lands.
        flx_price: The live Flyxcoin price at the moment this account was read.
        flx_basis: What the Flyxcoin held cost in all. Mined coins cost nothing.
        flx_realized: Profit, or loss if negative, on the Flyxcoin sold so far.
    """

    user_id: int
    wallet: int
    bank: int
    crypto: int
    miner: int
    security: int
    flx_price: int
    flx_basis: int = 0
    flx_realized: int = 0

    @property
    def net_worth(self) -> int:
        """Total value of the account in dollars, at the price it was read."""
        return economy.net_worth(self.wallet, self.bank, self.crypto, self.flx_price)

    @property
    def flx_unrealized(self) -> int:
        """Profit, or loss if negative, if every coin were sold at the price it was read."""
        return economy.flx_cost(self.crypto, self.flx_price) - self.flx_basis


@dataclass(frozen=True, slots=True)
class LotteryState:
    """The lottery as it currently stands.

    Attributes:
        pot: Dollars waiting to be won.
        draw: The draw now open for entries, counting from one.
        entrants: How many members have entered the open draw.
    """

    pot: int
    draw: int
    entrants: int


@dataclass(frozen=True, slots=True)
class GuidePost:
    """One published guide message, as the bot last left it.

    Attributes:
        position: Zero-based index of the section, which is also its order in
            the channel.
        channel_id: Channel the message was posted to.
        message_id: The message to edit when the section changes.
        checksum: Fingerprint of the text the message was last given, so an
            unchanged section costs no API call at all.
    """

    position: int
    channel_id: int
    message_id: int
    checksum: str


@dataclass(frozen=True, slots=True)
class JackpotState:
    """The open jackpot round as it currently stands.

    The pot is derived from the entries rather than stored beside them, so the
    two can never drift apart: every dollar in the pot is one an entrant is
    still recorded as having anted.

    Attributes:
        round_number: The round now accepting antes, counting from one.
        entries: Everyone in the round, in the order they entered.
    """

    round_number: int
    entries: tuple[jackpot.Entry, ...]

    @property
    def pot(self) -> int:
        """Dollars anted into the round so far."""
        return jackpot.total_pot(self.entries)

    @property
    def entrants(self) -> int:
        """How many members are in the round."""
        return len(self.entries)


@dataclass(frozen=True, slots=True)
class EscrowHold:
    """Two equal stakes held while a head-to-head match is played.

    Attributes:
        hold_id: Row id, which the match carries until it settles.
        game: Which game the stakes belong to, for the startup refund's log.
        first_user: One player.
        second_user: The other.
        stake: What each of them staked. The pot is twice this.
    """

    hold_id: int
    game: str
    first_user: int
    second_user: int
    stake: int

    @property
    def pot(self) -> int:
        """Both stakes together."""
        return self.stake * 2


@dataclass(frozen=True, slots=True)
class LeaderboardEntry:
    """One row of a ranked listing.

    Attributes:
        user_id: The member's Discord snowflake.
        amount: The ranked value in dollars.
    """

    user_id: int
    amount: int


@dataclass(frozen=True, slots=True)
class TournamentEntry:
    """One entrant's standing in a weekly tournament.

    Attributes:
        user_id: The member's Discord snowflake.
        net: Dollars won less dollars staked at the house's games since joining.
        wagered: Dollars staked at the house's games since joining.
    """

    user_id: int
    net: int
    wagered: int

    @property
    def qualified(self) -> bool:
        """Whether they have staked enough to be able to win."""
        return tournament.qualifies(self.wagered)


@dataclass(frozen=True, slots=True)
class TournamentResult:
    """How a week's tournament was settled.

    Attributes:
        week: The ISO week, such as ``2026-W42``.
        winner_id: Who took the pot, or ``None`` when it was refunded.
        pot: Every entry fee paid in.
        paid: What the winner was credited, zero on a refund.
        cut: What the house kept, zero on a refund.
        entrants: How many members had entered.
    """

    week: str
    winner_id: int | None
    pot: int
    paid: int
    cut: int
    entrants: int


@dataclass(frozen=True, slots=True)
class NetWorthPoint:
    """One member's net worth at one recorded moment.

    Attributes:
        at: Unix time of the snapshot.
        user_id: The member's Discord snowflake.
        net_worth: Wallet, bank, and Flyxcoin at that moment's price.
    """

    at: int
    user_id: int
    net_worth: int


@dataclass(frozen=True, slots=True)
class SupplyPoint:
    """All the money in the economy at one recorded moment, by where it sits.

    Attributes:
        at: Unix time of the snapshot.
        banks: Dollars deposited across every account.
        wallets: Dollars undeposited across every account.
        coins: Flyxcoin held across every account, valued at that moment's price.
    """

    at: int
    banks: int
    wallets: int
    coins: int


@dataclass(frozen=True, slots=True)
class Activity:
    """One thing a member did, for the website's feed.

    Attributes:
        at: Unix time.
        kind: ``won``, ``lost``, ``robbed``, ``paid``, ``bought``, ``sold``,
            ``badge``, ``jackpot`` or ``lottery``.
        user_id: Who did it.
        amount: Dollars, or coins for ``bought`` and ``sold``.
        other_id: The other member, in a robbery or a transfer.
        detail: The game played, or the badge earned.
    """

    at: float
    kind: str
    user_id: int
    amount: int = 0
    other_id: int | None = None
    detail: str = ""


#: How many things the feed remembers.
ACTIVITY_KEPT: Final = 200


@dataclass(frozen=True, slots=True)
class MemberBalance:
    """One member's money right now, with cash and coins kept apart.

    Kept apart so a caller can tell money moving from Flyxcoin's price moving:
    the price changes every member's net worth at once without anyone acting.

    Attributes:
        user_id: The member's Discord snowflake.
        cash: Wallet and bank together.
        coins: Flyxcoin held.
    """

    user_id: int
    cash: int
    coins: int


@dataclass(frozen=True, slots=True)
class ResetOutcome:
    """What a member's self-reset did, and what the next one would be worth.

    Attributes:
        resets: How long the member's chain of consecutive resets now is,
            counting this one. Back to ``1`` once a chain has expired.
        seed: Bank balance the fresh account was given, which is zero once the
            schedule in :func:`economy.reset_seed` has run out.
        next_seed: What another reset right now would seed, so the reply can
            say what it costs them before they spend it.
        full_seed_in: Seconds until the chain breaks and the seed goes back to
            :data:`economy.STARTING_BANK`.
    """

    resets: int
    seed: int
    next_seed: int
    full_seed_in: float


@dataclass(frozen=True, slots=True)
class DailyPayout:
    """What one day's interest run paid out.

    Attributes:
        day: The calendar day paid, ``YYYY-MM-DD`` in the bot's timezone. This
            is the primary key that makes the run idempotent, so it is the
            identity of the payout rather than a label on it.
        accounts: How many accounts were credited. Accounts whose payout
            rounded to zero are not counted, because nothing moved for them.
        total: Dollars created across every account.
    """

    day: str
    accounts: int
    total: int


@dataclass(frozen=True, slots=True)
class PendingClose:
    """A season the owner has asked to close at the next startup.

    Attributes:
        season: The season's year.
        channel_id: Where they asked, which is where the outcome is reported.
    """

    season: int
    channel_id: int


@dataclass(frozen=True, slots=True)
class PurgeResult:
    """What removing a member from the database actually deleted.

    Attributes:
        account: Whether a ``bank`` row was removed.
        lottery_entries: How many open-draw entries were removed.
        jackpot_entries: How many open-round jackpot antes were removed.
        escrow_holds: How many live matches were voided, each one refunding
            the opponent whose stake was still being held.
    """

    account: bool
    lottery_entries: int
    jackpot_entries: int = 0
    escrow_holds: int = 0

    @property
    def found(self) -> bool:
        """Whether the member existed anywhere in the database."""
        return (
            self.account
            or self.lottery_entries > 0
            or self.jackpot_entries > 0
            or self.escrow_holds > 0
        )


class Database:
    """An async wrapper around the bot's SQLite database.

    Instances are created with :meth:`connect` and closed with :meth:`close`, or
    used as an async context manager.
    """

    def __init__(self, connection: aiosqlite.Connection) -> None:
        """Wrap an open connection. Prefer :meth:`connect`."""
        self._db = connection
        # Falls back to the write connection until connect() attaches a
        # dedicated one; only connect() actually gives reads their own thread.
        self._reader = connection
        # A single connection cannot interleave transactions, so multi-statement
        # operations take this lock to serialize themselves.
        self._lock = asyncio.Lock()
        # ponytail: in memory, so a restart empties it. It is a feed of what is
        # happening, not a record; a table if anyone wants to scroll back.
        self.activity: deque[Activity] = deque(maxlen=ACTIVITY_KEPT)

    def _note(
        self,
        kind: str,
        user_id: int,
        amount: int = 0,
        *,
        other_id: int | None = None,
        detail: str = "",
    ) -> None:
        """Add a line to the feed."""
        self.activity.append(Activity(time.time(), kind, user_id, amount, other_id, detail))

    # ------------------------------------------------------------ lifecycle --

    @classmethod
    async def connect(cls, path: Path) -> Self:
        """Open the database, applying any pending migrations.

        Args:
            path: Location of the SQLite file. Parent directories are created.

        Returns:
            A ready-to-use database.
        """
        path.parent.mkdir(parents=True, exist_ok=True)
        # isolation_level=None puts the driver in autocommit mode, which lets
        # _transaction() control transaction boundaries explicitly.
        connection = await aiosqlite.connect(path, isolation_level=None)
        connection.row_factory = aiosqlite.Row

        # WAL lets reads proceed during a write, and NORMAL is the durability
        # level WAL is designed for.
        await connection.execute("PRAGMA journal_mode = WAL")
        await connection.execute("PRAGMA synchronous = NORMAL")
        await connection.execute("PRAGMA foreign_keys = ON")

        self = cls(connection)
        try:
            await self.migrate()
        except BaseException:
            # A half-open connection would keep the file locked and leak a
            # thread, so fail cleanly instead.
            await connection.close()
            raise

        # aiosqlite runs every statement on one connection's own dedicated
        # background thread, in the order it was queued. A read sharing the
        # writer's connection would sit behind whatever write (or WAL
        # checkpoint) is already running there, no matter how fast the read
        # itself is. WAL mode is built for concurrent readers, so a second
        # connection is what actually lets a read skip that queue.
        reader = await aiosqlite.connect(path, isolation_level=None)
        reader.row_factory = aiosqlite.Row
        await reader.execute("PRAGMA query_only = ON")
        self._reader = reader
        return self

    async def close(self) -> None:
        """Close the underlying connections."""
        if self._reader is not self._db:
            await self._reader.close()
        await self._db.close()

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[aiosqlite.Connection]:
        """Run a block inside one immediate transaction, rolling back on error."""
        # BEGIN and COMMIT sit inside the try: a task cancelled while either is
        # awaited still has it run on aiosqlite's thread, and a transaction
        # left open there fails every later BEGIN for the life of the process.
        async with self._lock:
            try:
                await self._db.execute("BEGIN IMMEDIATE")
                yield self._db
                await self._db.execute("COMMIT")
            except BaseException:
                with contextlib.suppress(sqlite3.OperationalError):
                    await self._db.execute("ROLLBACK")
                raise

    # ------------------------------------------------------------ migration --

    async def migrate(self) -> None:
        """Bring the schema up to :data:`SCHEMA_VERSION`.

        Migrations are idempotent and forward-only. A database created by
        version 1 of the bot starts at ``user_version = 0`` and is upgraded in
        place without losing rows.

        Raises:
            RuntimeError: If the database was written by a newer build.
        """
        async with self._db.execute("PRAGMA user_version") as cursor:
            row = await cursor.fetchone()
        current: int = row[0] if row else 0

        if current > SCHEMA_VERSION:
            msg = (
                f"database schema version {current} is newer than this build "
                f"supports ({SCHEMA_VERSION}); upgrade the bot"
            )
            raise RuntimeError(msg)
        if current == SCHEMA_VERSION:
            log.debug("Schema is up to date at version %d", current)
            return

        log.info("Migrating schema from version %d to %d", current, SCHEMA_VERSION)
        for version in range(current + 1, SCHEMA_VERSION + 1):
            # One transaction per migration, version bump included: in
            # autocommit each statement committed alone, so a crash between
            # migration 2's DELETE and its merged INSERT lost that member.
            async with self._transaction() as db:
                await _MIGRATIONS[version](db)
                await db.execute(f"PRAGMA user_version = {version}")
            log.info("Applied migration %d", version)

    # ---------------------------------------------------------------- reads --

    async def get_account(self, user_id: int) -> Account:
        """Return a member's account, creating it with starting funds if new.

        Args:
            user_id: The member's Discord snowflake.

        Returns:
            The member's current balances.

        Raises:
            RuntimeError: If the account disappears between creation and read.
        """
        account = await self.find_account(user_id)
        if account is not None:
            return account

        # Under the lock, or the insert joins whatever transaction another
        # coroutine has open on the writer and is rolled back along with it.
        async with self._transaction():
            await self.ensure_account(user_id)
        created = await self.find_account(user_id)
        if created is None:  # pragma: no cover - only on a concurrent DELETE
            msg = f"account {user_id} vanished immediately after creation"
            raise RuntimeError(msg)
        return created

    async def find_account(self, user_id: int) -> Account | None:
        """Return a member's account, or ``None`` when they have never played."""
        async with self._reader.execute(
            "SELECT b.wallet, b.bank, b.crypto, b.miner, m.price AS flx_price, "
            "COALESCE(s.level, 0) AS security, "
            "COALESCE(f.cost, 0) AS flx_basis, COALESCE(f.realized, 0) AS flx_realized "
            "FROM bank b JOIN market m ON m.id = 1 "
            "LEFT JOIN security s ON s.user = b.user "
            "LEFT JOIN flx_basis f ON f.user = b.user "
            "WHERE b.user = ?",
            (user_id,),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            return None
        return Account(
            user_id=user_id,
            wallet=row["wallet"],
            bank=row["bank"],
            crypto=row["crypto"],
            miner=row["miner"],
            security=row["security"],
            flx_price=row["flx_price"],
            flx_basis=row["flx_basis"],
            flx_realized=row["flx_realized"],
        )

    async def ensure_account(self, user_id: int) -> None:
        """Create an account with starting funds if the member has none."""
        await self._db.execute(
            "INSERT INTO bank (wallet, bank, crypto, miner, user) "
            "VALUES (?, ?, 0, 0, ?) ON CONFLICT(user) DO NOTHING",
            (economy.STARTING_WALLET, economy.STARTING_BANK, user_id),
        )

    async def total_crypto(self) -> int:
        """Return the number of Flyxcoin in circulation across all accounts."""
        async with self._reader.execute(
            "SELECT COALESCE(SUM(crypto), 0) AS total FROM bank WHERE crypto > 0"
        ) as cursor:
            row = await cursor.fetchone()
        return int(row["total"]) if row else 0

    async def top_net_worth(self, limit: int = economy.LEADERBOARD_SIZE) -> list[LeaderboardEntry]:
        """Return the richest members by net worth, highest first."""
        price = await self.get_flx_price()
        return await self._ranked(f"wallet + bank + (crypto * {price})", limit=limit)

    async def get_flx_price(self) -> int:
        """Return the live Flyxcoin price."""
        async with self._reader.execute("SELECT price FROM market WHERE id = 1") as cursor:
            row = await cursor.fetchone()
        if row is None:  # pragma: no cover - migration 4 guarantees the row
            return economy.FLX_PRICE
        return int(row["price"])

    async def get_market(self) -> economy.MarketState:
        """Return the whole market state: price, regime, and run length left.

        The tick needs all three together, and reading them in one statement is
        what keeps a price from being advanced under a regime it did not come
        from.
        """
        return await self._read_market(self._reader)

    @staticmethod
    async def _read_market(db: aiosqlite.Connection) -> economy.MarketState:
        """Read the whole market state on the given connection."""
        async with db.execute(
            "SELECT price, regime, regime_ticks FROM market WHERE id = 1"
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:  # pragma: no cover - migration 4 guarantees the row
            return economy.MarketState(price=economy.FLX_PRICE)
        return economy.MarketState(
            price=int(row["price"]),
            regime=row["regime"],
            ticks_left=int(row["regime_ticks"]),
        )

    async def update_market(
        self, step: Callable[[economy.MarketState], economy.MarketState]
    ) -> tuple[economy.MarketState, economy.MarketState]:
        """Replace the market with ``step`` of it, reading and writing in one transaction.

        The scheduled tick and the owner's steering both go through here.
        Each used to read, await, then write, so one landing between the
        other's read and write was overwritten: a run armed mid-tick vanished,
        or a tick's move was put back.

        Args:
            step: Takes the market as stored and returns what to store instead.

        Returns:
            The market before and after.

        Raises:
            ValueError: If ``step`` returns a price that is not positive.
        """
        async with self._transaction() as db:
            before = await self._read_market(db)
            after = step(before)
            if after.price <= 0:
                msg = "price must be positive"
                raise ValueError(msg)
            await db.execute(
                "UPDATE market SET price = ?, regime = ?, regime_ticks = ? WHERE id = 1",
                (after.price, after.regime, after.ticks_left),
            )
        return before, after

    async def set_market(self, state: economy.MarketState) -> None:
        """Store the whole market state. Used by the scheduled market tick.

        Args:
            state: The market as the tick left it.

        Raises:
            ValueError: If the price is not positive.
        """
        if state.price <= 0:
            msg = "price must be positive"
            raise ValueError(msg)
        async with self._transaction() as db:
            await db.execute(
                "UPDATE market SET price = ?, regime = ?, regime_ticks = ? WHERE id = 1",
                (state.price, state.regime, state.ticks_left),
            )

    async def record_history(self, at: int, price: int) -> None:
        """Record the Flyxcoin price, and every balance once an hour.

        Called by the market tick, which is the bot's only steady clock. The
        price is kept every tick because a run lasts about an hour and an hourly
        price would show it as two points. Balances are kept hourly because
        there is a row per member rather than one, and they share this moment's
        ``at`` with the price, so a snapshot's net worth is always computed at
        the price it was taken under.

        Args:
            at: Unix time of the tick.
            price: The price the tick left.
        """
        async with self._transaction() as db:
            await db.execute(
                "INSERT OR REPLACE INTO price_history (at, price) VALUES (?, ?)", (at, price)
            )
            await db.execute(
                "INSERT OR IGNORE INTO balance_history (at, user, wallet, bank, crypto) "
                "SELECT ?, user, wallet, bank, crypto FROM bank "
                "WHERE ? >= (SELECT COALESCE(MAX(at), 0) FROM balance_history) + ?",
                (at, at, _BALANCE_SNAPSHOT_SECONDS),
            )

    async def price_history(self, since: int, every: int = 1) -> list[tuple[int, int]]:
        """Return this season's ``(at, price)`` records from ``since`` on, oldest first.

        Args:
            since: Unix time to start from.
            every: Seconds one record stands for. The last in each stretch is
                kept, so a season-long chart is not a season of five-minute
                ticks.
        """
        async with self._reader.execute(
            "SELECT MAX(p.at) AS last, p.price FROM price_history AS p "  # noqa: S608
            f"WHERE p.at >= MAX(?, {_SEASON_START}) GROUP BY p.at / ? ORDER BY last",
            (since, every),
        ) as cursor:
            rows = await cursor.fetchall()
        return [(int(row["last"]), int(row["price"])) for row in rows]

    async def net_worth_history(self, since: int, every: int = 1) -> list[NetWorthPoint]:
        """Return this season's balance snapshots, thinned as :meth:`price_history` is."""
        async with self._reader.execute(
            "SELECT b.at, b.user, b.wallet + b.bank + b.crypto * p.price AS net_worth "  # noqa: S608
            "FROM balance_history AS b JOIN price_history AS p USING (at) "
            f"WHERE {_SNAPSHOTS} ORDER BY b.at, b.user",
            (since, every),
        ) as cursor:
            rows = await cursor.fetchall()
        return [
            NetWorthPoint(at=int(row["at"]), user_id=int(row["user"]), net_worth=row["net_worth"])
            for row in rows
        ]

    async def supply_history(self, since: int, every: int = 1) -> list[SupplyPoint]:
        """Return the economy's total money at each snapshot :meth:`net_worth_history` keeps."""
        async with self._reader.execute(
            "SELECT b.at, SUM(b.bank) AS banks, SUM(b.wallet) AS wallets, "  # noqa: S608
            "SUM(b.crypto * p.price) AS coins "
            "FROM balance_history AS b JOIN price_history AS p USING (at) "
            f"WHERE {_SNAPSHOTS} GROUP BY b.at ORDER BY b.at",
            (since, every),
        ) as cursor:
            rows = await cursor.fetchall()
        return [
            SupplyPoint(
                at=int(row["at"]),
                banks=int(row["banks"]),
                wallets=int(row["wallets"]),
                coins=int(row["coins"]),
            )
            for row in rows
        ]

    async def current_supply(self, at: int, price: int) -> SupplyPoint:
        """Return the economy's total money as it stands now, in the shape of a snapshot.

        The hourly snapshots are the history; this is the live end of it, so
        a chart can finish on the present rather than on the last hour.

        Args:
            at: The moment to stamp it with.
            price: The Flyxcoin price to value coins at, so the caller can use
                the same price it shows everywhere else.
        """
        async with self._reader.execute(
            "SELECT COALESCE(SUM(bank), 0) AS banks, COALESCE(SUM(wallet), 0) AS wallets, "
            "COALESCE(SUM(crypto), 0) AS coins FROM bank"
        ) as cursor:
            row = await cursor.fetchone()
        assert row is not None  # noqa: S101 - an aggregate always returns a row
        return SupplyPoint(
            at=at,
            banks=int(row["banks"]),
            wallets=int(row["wallets"]),
            coins=int(row["coins"]) * price,
        )

    async def net_worths(self, price: int) -> list[int]:
        """Return every account's net worth right now, valuing coins at ``price``."""
        async with self._reader.execute(
            "SELECT wallet + bank + crypto * ? AS worth FROM bank", (price,)
        ) as cursor:
            rows = await cursor.fetchall()
        return [int(row["worth"]) for row in rows]

    async def member_balances(self, price: int, limit: int) -> list[MemberBalance]:
        """Return the richest ``limit`` members' cash and coins, richest first at ``price``."""
        async with self._reader.execute(
            "SELECT user, wallet + bank AS cash, crypto FROM bank "
            "ORDER BY wallet + bank + crypto * ? DESC, user ASC LIMIT ?",
            (price, limit),
        ) as cursor:
            rows = await cursor.fetchall()
        return [
            MemberBalance(user_id=int(row["user"]), cash=int(row["cash"]), coins=int(row["crypto"]))
            for row in rows
        ]

    async def coins_bought_today(self, day: str, user_id: int) -> int:
        """Return how much Flyxcoin a member has already bought on ``day``.

        Args:
            day: Calendar day, ``YYYY-MM-DD`` in the bot's timezone.
            user_id: The member's Discord snowflake.

        Returns:
            Coins bought so far today, zero when they have bought none.
        """
        async with self._reader.execute(
            "SELECT coins FROM flx_purchases WHERE day = ? AND user = ?", (day, user_id)
        ) as cursor:
            row = await cursor.fetchone()
        return int(row["coins"]) if row is not None else 0

    @staticmethod
    async def _read_flx_price(db: aiosqlite.Connection) -> int:
        """Read the live Flyxcoin price for use inside an already-open transaction.

        Args:
            db: Connection to read on, so the read joins the open transaction
                and a trade always charges whatever price it actually reads.

        Returns:
            The current price.
        """
        async with db.execute("SELECT price FROM market WHERE id = 1") as cursor:
            row = await cursor.fetchone()
        if row is None:  # pragma: no cover - migration 4 guarantees the row
            return economy.FLX_PRICE
        return int(row["price"])

    async def top_crypto(self, limit: int = economy.FLX_HOLDERS_SHOWN) -> list[LeaderboardEntry]:
        """Return the largest Flyxcoin holdings, highest first.

        The amount is a coin count rather than a money figure, so a caller
        renders it with :func:`embeds.coins` and not :func:`embeds.money`.
        """
        return await self._ranked("crypto", limit=limit)

    async def top_wallets(self, limit: int = economy.LEADERBOARD_SIZE) -> list[LeaderboardEntry]:
        """Return the largest undeposited wallets, highest first."""
        return await self._ranked("wallet", limit=limit)

    async def _ranked(self, expression: str, limit: int) -> list[LeaderboardEntry]:
        """Return the top ``limit`` accounts by a SQL ``expression``.

        Args:
            expression: A SQL expression over the ``bank`` columns. It is
                interpolated into the query, so it must never be built from
                user input. Call sites pass a module-level constant or a
                previously-read integer, never raw text.
            limit: Maximum rows to return.

        Returns:
            Ranked entries with a positive amount, highest first. Ties break on
            user ID so the ordering is stable between calls.
        """
        # `expression` is a trusted module-level constant, never user input.
        query = (
            f"SELECT user, {expression} AS amount FROM bank "  # noqa: S608
            f"WHERE {expression} > 0 ORDER BY amount DESC, user ASC LIMIT ?"
        )
        async with self._reader.execute(query, (limit,)) as cursor:
            rows = await cursor.fetchall()
        return [LeaderboardEntry(user_id=row["user"], amount=row["amount"]) for row in rows]

    # --------------------------------------------------------------- writes --

    async def add_wallet(self, user_id: int, amount: int) -> None:
        """Add ``amount`` dollars to a wallet. A negative amount debits it.

        Args:
            user_id: The member's Discord snowflake.
            amount: Signed dollar change.

        Raises:
            InsufficientFundsError: If the change would overdraw the wallet.
        """
        await self._adjust(user_id, column="wallet", amount=amount, currency="funds")

    async def stake(self, user_id: int, amount: int) -> float | None:
        """Debit a wager from the wallet, and mark which account paid it.

        A self-reset replaces the account while a game can still be in play,
        so a payout has to know whether it is going back to the account that
        staked. The marker is that account's ``last_reset``, read in the same
        transaction as the debit, and :meth:`pay_winnings` credits only an
        account that still carries it.

        Args:
            user_id: The member's Discord snowflake.
            amount: Dollars to stake. Must be positive.

        Returns:
            When the member last reset themselves, or ``None`` if never.

        Raises:
            InsufficientFundsError: If the wallet cannot cover the stake.
            ValueError: If ``amount`` is not positive.
        """
        async with self._transaction() as db:
            return await self._debit_stake(db, user_id, amount)

    async def hold_wager(self, user_id: int, amount: int) -> tuple[int, float | None]:
        """Stake a wager that stays in play across button presses, and record it.

        A board's stake otherwise exists only in a view in memory, so a restart
        mid-round would destroy it. The ``wagers`` row is the record
        :meth:`refund_all_wagers` hands back at startup, written in the same
        transaction as the debit so neither can happen without the other.

        Args:
            user_id: The member's Discord snowflake.
            amount: Dollars to stake. Must be positive.

        Returns:
            The wager's id, and the reset marker :meth:`stake` would return.

        Raises:
            InsufficientFundsError: If the wallet cannot cover the stake.
            ValueError: If ``amount`` is not positive.
        """
        async with self._transaction() as db:
            marker = await self._debit_stake(db, user_id, amount)
            cursor = await db.execute(
                "INSERT INTO wagers (user, amount) VALUES (?, ?)", (user_id, amount)
            )
            assert cursor.lastrowid is not None  # noqa: S101 - an INSERT always sets it
            return cursor.lastrowid, marker

    async def _debit_stake(
        self, db: aiosqlite.Connection, user_id: int, amount: int
    ) -> float | None:
        """Debit a stake on an open transaction and return the reset marker."""
        if amount <= 0:
            msg = "a stake must be positive"
            raise ValueError(msg)

        await self.ensure_account(user_id)
        cursor = await db.execute(
            "UPDATE bank SET wallet = wallet - ? WHERE user = ? AND wallet >= ?",
            (amount, user_id, amount),
        )
        if cursor.rowcount == 0:
            raise InsufficientFundsError(await self._read_column(db, user_id, "wallet"), amount)
        async with db.execute("SELECT last_reset FROM resets WHERE user = ?", (user_id,)) as cursor:
            row = await cursor.fetchone()
        return float(row["last_reset"]) if row is not None else None

    async def pay_winnings(
        self,
        user_id: int,
        amount: int,
        reset_marker: float | None,
        wager_id: int | None = None,
    ) -> bool:
        """Credit a wager's payout, unless the account that staked it is gone.

        The guard is in the ``WHERE`` clause: the credit lands only while the
        member's ``last_reset`` still matches what :meth:`stake` read. A reset
        in between forfeits the payout rather than handing it to the fresh
        account -- otherwise staking a wallet into a board, resetting for the
        seed, and then cashing out made a reset cost nothing.

        Args:
            user_id: The member's Discord snowflake.
            amount: Dollars to credit.
            reset_marker: What :meth:`stake` returned for this wager.
            wager_id: What :meth:`hold_wager` returned, if the stake was held.
                Its row is released here, and a row a reset or purge already
                released forfeits the payout -- which is what stops a purged
                member's board founding a fresh account to pay into.

        Returns:
            Whether the payout was credited.
        """
        async with self._transaction() as db:
            if wager_id is not None:
                held = await db.execute("DELETE FROM wagers WHERE id = ?", (wager_id,))
                if held.rowcount == 0:
                    return False
            await self.ensure_account(user_id)
            cursor = await db.execute(
                "UPDATE bank SET wallet = wallet + ? WHERE user = ? "
                "AND (SELECT last_reset FROM resets WHERE user = ?) IS ?",
                (amount, user_id, user_id, reset_marker),
            )
            return cursor.rowcount > 0

    # ------------------------------------------------------------ tournament --

    async def join_tournament(self, user_id: int, week: str, now: float) -> bool:
        """Buy a member into a week's tournament, paying the fee from their bank.

        Args:
            user_id: The member's Discord snowflake.
            week: The week being entered, from :func:`tournament.week_of`.
            now: Unix time, which breaks a tie in favour of the earlier entrant.

        Returns:
            ``False`` if they were already in, in which case nothing is charged.

        Raises:
            InsufficientFundsError: If their bank cannot cover the fee.
        """
        fee = tournament.ENTRY_FEE
        async with self._transaction() as db:
            async with db.execute(
                "SELECT 1 FROM tournament_entries WHERE week = ? AND user = ?", (week, user_id)
            ) as cursor:
                if await cursor.fetchone() is not None:
                    return False
            await self.ensure_account(user_id)
            debit = await db.execute(
                "UPDATE bank SET bank = bank - ? WHERE user = ? AND bank >= ?",
                (fee, user_id, fee),
            )
            if debit.rowcount == 0:
                raise InsufficientFundsError(
                    await self._read_column(db, user_id, "bank"), fee, "bank funds"
                )
            await db.execute(
                "INSERT INTO tournament_entries (week, user, fee, joined) VALUES (?, ?, ?, ?)",
                (week, user_id, fee, now),
            )
            return True

    async def record_house_play(
        self, user_id: int, staked: int, returned: int, *, game: str = "", **feats: int
    ) -> None:
        """Count one settled house wager towards the member's tournament score and career.

        The tournament score lands on the newest week they entered, which is
        the only one still open: a week's entries are deleted when it settles.
        A member who has not entered has no row there, so only their career
        counts it.

        Args:
            user_id: The member's Discord snowflake.
            staked: Everything staked on the wager.
            returned: Everything the wager paid back, zero on a loss.
            game: What was played, for the feed.
            feats: Career counters the game reports for itself, such as
                ``derby_wins=1``. Zeroes are skipped.
        """
        async with self._transaction() as db:
            await db.execute(
                "UPDATE tournament_entries SET net = net + ?, wagered = wagered + ? "
                "WHERE user = ? AND week = "
                "(SELECT MAX(week) FROM tournament_entries WHERE user = ?)",
                (returned - staked, staked, user_id, user_id),
            )
            await _add_career(db, user_id, plays=1, wagered=staked, **feats)
            await _raise_career(
                db,
                user_id,
                best_multiple=achievements.best_multiple(staked, returned),
                best_profit=returned - staked,
            )
        if returned != staked:
            won = returned > staked
            self._note(
                "won" if won else "lost",
                user_id,
                returned if won else staked - returned,
                detail=game,
            )

    # --------------------------------------------------------- achievements --

    async def career(self, user_id: int) -> dict[str, int]:
        """Return a member's lifetime career stats. A stat never counted is absent."""
        async with self._reader.execute(
            "SELECT stat, value FROM career WHERE user = ?", (user_id,)
        ) as cursor:
            return {row["stat"]: int(row["value"]) for row in await cursor.fetchall()}

    async def earned_achievements(self, user_id: int) -> dict[str, float]:
        """Return the achievements a member has been awarded, as key to Unix time."""
        async with self._reader.execute(
            "SELECT key, earned FROM achievements WHERE user = ?", (user_id,)
        ) as cursor:
            return {row["key"]: float(row["earned"]) for row in await cursor.fetchall()}

    async def achievement_values(self, user_id: int) -> dict[str, int] | None:
        """Return everything :func:`achievements.earned` reads, or ``None`` with no account.

        That is the career stats beside the account as it stands now, valued
        at the live price.
        """
        account = await self.find_account(user_id)
        if account is None:
            return None
        return (
            await self.career(user_id)
            | {
                "miner": account.miner,
                "security": account.security,
                "crypto": account.crypto,
                "net_worth": account.net_worth,
            }
            | await self._season_values(user_id)
        )

    async def _season_values(self, user_id: int) -> dict[str, int]:
        """Return how many seasons a member has finished, and how well."""
        async with self._reader.execute(
            "SELECT COUNT(*) AS seasons, COALESCE(SUM(place <= 3), 0) AS podiums, "
            "COALESCE(SUM(place = 1), 0) AS season_wins FROM season_standings WHERE user = ?",
            (user_id,),
        ) as cursor:
            row = await cursor.fetchone()
        assert row is not None  # noqa: S101 - an aggregate always returns a row
        return {key: int(row[key]) for key in ("seasons", "podiums", "season_wins")}

    async def trophies(self, user_id: int) -> list[achievements.Trophy]:
        """Return where a member finished every closed season, newest first."""
        async with self._reader.execute(
            "SELECT season, place, net_worth, "
            "(SELECT COUNT(*) FROM season_standings a WHERE a.season = s.season) AS accounts "
            "FROM season_standings s WHERE user = ? ORDER BY season DESC",
            (user_id,),
        ) as cursor:
            return [
                achievements.Trophy(
                    int(row["season"]),
                    int(row["place"]),
                    int(row["accounts"]),
                    int(row["net_worth"]),
                )
                for row in await cursor.fetchall()
            ]

    async def achievement_holders(self) -> tuple[dict[str, int], int]:
        """Return how many members hold each badge, and how many hold any at all.

        Measured against members who hold something rather than against open
        accounts: badges outlive a season and accounts do not, so on January 1
        every badge would otherwise read as held by more than everybody.
        """
        async with self._reader.execute(
            "SELECT key, COUNT(*) AS held FROM achievements GROUP BY key"
        ) as cursor:
            held = {row["key"]: int(row["held"]) for row in await cursor.fetchall()}
        async with self._reader.execute(
            "SELECT COUNT(DISTINCT user) AS members FROM achievements"
        ) as cursor:
            row = await cursor.fetchone()
        return held, int(row["members"]) if row else 0

    async def title_choices(self, user_id: int) -> dict[str, str]:
        """Return every title a member may wear, as key to text, best known first."""
        held = await self.earned_achievements(user_id)
        trophies = {t.key: f"{t.emoji} {t.name}" for t in await self.trophies(user_id)}
        return trophies | {a.key: f"{a.emoji} {a.name}" for a in achievements.ALL if a.key in held}

    async def set_title(self, user_id: int, key: str | None) -> bool:
        """Wear a title, or take it off with ``None``.

        Returns:
            ``False`` if the member has not earned it.
        """
        if key is not None and key not in await self.title_choices(user_id):
            return False
        async with self._transaction() as db:
            if key is None:
                await db.execute("DELETE FROM titles WHERE user = ?", (user_id,))
            else:
                await db.execute(
                    "INSERT INTO titles (user, key) VALUES (?, ?) "
                    "ON CONFLICT (user) DO UPDATE SET key = excluded.key",
                    (user_id, key),
                )
        return True

    async def title(self, user_id: int) -> str | None:
        """Return the title a member is wearing, as text, or ``None``."""
        return (await self.titles([user_id])).get(user_id)

    async def titles(self, user_ids: Sequence[int]) -> dict[int, str]:
        """Return the titles worn among ``user_ids``. Anyone without one is absent."""
        marks = ",".join("?" * len(user_ids))
        async with self._reader.execute(
            f"SELECT user, key FROM titles WHERE user IN ({marks})",  # noqa: S608 - only marks
            tuple(user_ids),
        ) as cursor:
            worn = [(int(row["user"]), str(row["key"])) for row in await cursor.fetchall()]
        shown = {}
        for user_id, key in worn:
            badge = achievements.BY_KEY.get(key)
            if badge is not None:
                shown[user_id] = f"{badge.emoji} {badge.name}"
                continue
            for trophy in await self.trophies(user_id):
                if trophy.key == key:
                    shown[user_id] = f"{trophy.emoji} {trophy.name}"
        return shown

    async def claim_achievements(self, user_id: int, now: float) -> list[achievements.Achievement]:
        """Award every achievement a member has reached and not yet been given.

        Cheap when there is nothing new, which is almost every call: the check
        reads on the reader connection and only takes the writer for an award.
        The primary key is what stops a badge being awarded twice, so two
        commands finishing together cannot both announce one.

        Args:
            user_id: The member's Discord snowflake.
            now: Unix time, recorded against each award.

        Returns:
            The achievements awarded by this call, in catalogue order.
        """
        values = await self.achievement_values(user_id)
        if values is None:
            return []
        held = await self.earned_achievements(user_id)
        due = [a for a in achievements.earned(values) if a.key not in held]
        if not due:
            return []
        awarded = []
        async with self._transaction() as db:
            for achievement in due:
                cursor = await db.execute(
                    "INSERT INTO achievements (user, key, earned) VALUES (?, ?, ?) "
                    "ON CONFLICT (user, key) DO NOTHING",
                    (user_id, achievement.key, now),
                )
                if cursor.rowcount:
                    awarded.append(achievement)
        for achievement in awarded:
            self._note("badge", user_id, detail=achievement.name)
        return awarded

    async def grab_drop(self, user_id: int, amount: int) -> None:
        """Credit a supply drop to the member who grabbed it, and count it."""
        async with self._transaction() as db:
            await self.ensure_account(user_id)
            await db.execute(
                "UPDATE bank SET wallet = wallet + ? WHERE user = ?", (amount, user_id)
            )
            await _add_career(db, user_id, drops=1)

    async def tournament_standings(
        self, week: str, limit: int = tournament.STANDINGS_SHOWN
    ) -> tuple[int, int, list[TournamentEntry]]:
        """Return a week's pot, its entrant count, and its leaders.

        Leaders are ranked the way the week will be settled: best net result
        first, the earlier entrant ahead on a tie. Entrants who have not yet
        qualified are listed in that order too, so a member can see where they
        would stand.

        Args:
            week: The ISO week.
            limit: How many entrants to return.

        Returns:
            ``(pot, entrants, leaders)``.
        """
        async with self._reader.execute(
            "SELECT COALESCE(SUM(fee), 0) AS pot, COUNT(*) AS entrants "
            "FROM tournament_entries WHERE week = ?",
            (week,),
        ) as cursor:
            row = await cursor.fetchone()
        async with self._reader.execute(
            "SELECT user, net, wagered FROM tournament_entries WHERE week = ? "
            "ORDER BY net DESC, joined ASC LIMIT ?",
            (week, limit),
        ) as cursor:
            rows = await cursor.fetchall()
        leaders = [TournamentEntry(r["user"], r["net"], r["wagered"]) for r in rows]
        pot, entrants = (int(row["pot"]), int(row["entrants"])) if row else (0, 0)
        return pot, entrants, leaders

    async def tournament_entry(self, week: str, user_id: int) -> TournamentEntry | None:
        """Return a member's standing in a week, or ``None`` if they are not in it."""
        async with self._reader.execute(
            "SELECT user, net, wagered FROM tournament_entries WHERE week = ? AND user = ?",
            (week, user_id),
        ) as cursor:
            row = await cursor.fetchone()
        return TournamentEntry(row["user"], row["net"], row["wagered"]) if row else None

    async def open_tournament_weeks(self) -> list[str]:
        """Return every week that still has entries, oldest first."""
        async with self._reader.execute(
            "SELECT DISTINCT week FROM tournament_entries ORDER BY week"
        ) as cursor:
            return [row["week"] for row in await cursor.fetchall()]

    async def settle_tournament(self, week: str, now: float) -> TournamentResult | None:
        """Pay out a finished week, or refund it, exactly once.

        The winner is chosen inside the same transaction that pays them, so a
        member reset or purged a moment earlier cannot be read from a stale
        list and paid anyway. The week's row in ``tournament_results`` is
        claimed by its primary key, so settling twice is impossible.

        Args:
            week: The ISO week to settle. Must already be over.
            now: Unix time, recorded with the result.

        Returns:
            How it was settled, or ``None`` if it already had been.
        """
        async with self._transaction() as db:
            claimed = await db.execute(
                "INSERT INTO tournament_results (week, pot, paid, entrants, settled) "
                "VALUES (?, 0, 0, 0, ?) ON CONFLICT (week) DO NOTHING",
                (week, now),
            )
            if claimed.rowcount == 0:
                return None
            async with db.execute(
                "SELECT user, fee, net, wagered FROM tournament_entries WHERE week = ? "
                "ORDER BY net DESC, joined ASC",
                (week,),
            ) as cursor:
                rows = list(await cursor.fetchall())
            pot = sum(int(row["fee"]) for row in rows)
            qualified = [row for row in rows if tournament.qualifies(row["wagered"])]

            winner: int | None = None
            paid = cut = 0
            if len(qualified) >= tournament.MIN_ENTRANTS:
                winner = int(qualified[0]["user"])
                cut = tournament.house_cut(pot)
                paid = pot - cut
                await self.ensure_account(winner)
                await db.execute("UPDATE bank SET bank = bank + ? WHERE user = ?", (paid, winner))
                await _add_career(db, winner, tournament_wins=1)
            else:
                for row in rows:
                    await db.execute(
                        "UPDATE bank SET bank = bank + ? WHERE user = ?", (row["fee"], row["user"])
                    )

            await db.execute(
                "UPDATE tournament_results SET winner = ?, pot = ?, paid = ?, entrants = ? "
                "WHERE week = ?",
                (winner, pot, paid, len(rows), week),
            )
            await db.execute("DELETE FROM tournament_entries WHERE week = ?", (week,))
            return TournamentResult(week, winner, pot, paid, cut, len(rows))

    async def last_tournament_result(self) -> TournamentResult | None:
        """Return the most recently settled week, or ``None`` before the first."""
        async with self._reader.execute(
            "SELECT week, winner, pot, paid, entrants FROM tournament_results "
            "ORDER BY week DESC LIMIT 1"
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            return None
        cut = row["pot"] - row["paid"] if row["winner"] is not None else 0
        return TournamentResult(
            row["week"], row["winner"], row["pot"], row["paid"], cut, row["entrants"]
        )

    async def release_wager(self, wager_id: int) -> None:
        """Forget a held wager that settled as a loss, so nothing is refunded."""
        async with self._transaction() as db:
            await db.execute("DELETE FROM wagers WHERE id = ?", (wager_id,))

    async def refund_all_wagers(self) -> int:
        """Hand back every held wager, and release them all.

        Used at startup, where a held wager can only belong to a board a
        restart interrupted. A member purged or reset since has no row left
        here, so nothing lands in an account that did not stake it.

        Returns:
            How many wagers were refunded.
        """
        async with self._transaction() as db:
            async with db.execute("SELECT user, amount FROM wagers") as cursor:
                rows = list(await cursor.fetchall())
            for row in rows:
                await db.execute(
                    "UPDATE bank SET wallet = wallet + ? WHERE user = ?",
                    (row["amount"], row["user"]),
                )
            await db.execute("DELETE FROM wagers")
            return len(rows)

    async def add_bank(self, user_id: int, amount: int) -> None:
        """Add ``amount`` dollars to a bank balance. A negative amount debits it.

        Args:
            user_id: The member's Discord snowflake.
            amount: Signed dollar change.

        Raises:
            InsufficientFundsError: If the change would overdraw the bank balance.
        """
        await self._adjust(user_id, column="bank", amount=amount, currency="funds")

    async def add_crypto(self, user_id: int, amount: int) -> None:
        """Add ``amount`` Flyxcoin. A negative amount debits them.

        Args:
            user_id: The member's Discord snowflake.
            amount: Signed coin change.

        Raises:
            InsufficientFundsError: If the change would leave a negative balance.
        """
        await self._adjust(user_id, column="crypto", amount=amount, currency="Flyxcoin")

    async def _adjust(self, user_id: int, *, column: str, amount: int, currency: str) -> None:
        """Apply a relative change to one balance column.

        The non-negative guard is part of the UPDATE statement, so a concurrent
        command cannot slip a debit past a balance check.

        Args:
            user_id: The member's Discord snowflake.
            column: One of ``wallet``, ``bank``, or ``crypto``.
            amount: Signed change to apply.
            currency: Name used in the error message when the change is refused.

        Raises:
            InsufficientFundsError: If the change would leave a negative balance.
            ValueError: If ``column`` is not a balance column.
        """
        if column not in _BALANCE_COLUMNS:
            msg = f"unsupported balance column: {column!r}"
            raise ValueError(msg)

        async with self._transaction() as db:
            await self.ensure_account(user_id)
            cursor = await db.execute(
                # `column` is validated against _BALANCE_COLUMNS above.
                f"UPDATE bank SET {column} = {column} + ? WHERE user = ? AND {column} + ? >= 0",  # noqa: S608
                (amount, user_id, amount),
            )
            if cursor.rowcount == 0:
                raise InsufficientFundsError(
                    await self._read_column(db, user_id, column), abs(amount), currency
                )
            if column == "crypto" and amount < 0:
                await self._take_basis(db, user_id, -amount)

    @staticmethod
    async def _read_column(db: aiosqlite.Connection, user_id: int, column: str) -> int:
        """Read one already-validated balance column, defaulting to zero.

        Args:
            db: Connection to read on, so the read joins the open transaction.
            user_id: The member's Discord snowflake.
            column: A column name that the caller has already validated.

        Returns:
            The current balance, or ``0`` when the account is missing.
        """
        async with db.execute(
            # `column` is validated by the caller against _BALANCE_COLUMNS.
            f"SELECT {column} AS balance FROM bank WHERE user = ?",  # noqa: S608
            (user_id,),
        ) as cursor:
            row = await cursor.fetchone()
        return int(row["balance"]) if row else 0

    async def transfer(self, user_id: int, *, source: str, destination: str, amount: int) -> None:
        """Move money between a member's own wallet and bank.

        Args:
            user_id: The member's Discord snowflake.
            source: Column to debit, ``"wallet"`` or ``"bank"``.
            destination: Column to credit, ``"wallet"`` or ``"bank"``.
            amount: Dollars to move. Must not be negative.

        Raises:
            InsufficientFundsError: If the source balance is too small.
            ValueError: If ``amount`` is negative or a column is not cash.
        """
        if amount < 0:
            msg = "transfer amount must not be negative"
            raise ValueError(msg)
        if not {source, destination} <= _CASH_COLUMNS:
            msg = f"unsupported cash columns: {source!r} -> {destination!r}"
            raise ValueError(msg)

        async with self._transaction() as db:
            await self.ensure_account(user_id)
            cursor = await db.execute(
                # Both columns are validated against _CASH_COLUMNS above.
                f"UPDATE bank SET {source} = {source} - ?, {destination} = {destination} + ? "  # noqa: S608
                f"WHERE user = ? AND {source} >= ?",
                (amount, amount, user_id, amount),
            )
            if cursor.rowcount == 0:
                raise InsufficientFundsError(await self._read_column(db, user_id, source), amount)

    async def _take_basis(self, db: aiosqlite.Connection, user_id: int, amount: int) -> int:
        """Take the cost of coins that have just left a holding, and return it."""
        async with db.execute(
            "SELECT b.crypto, f.cost FROM bank b JOIN flx_basis f ON f.user = b.user "
            "WHERE b.user = ?",
            (user_id,),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            return 0
        share = economy.flx_cost_share(int(row["cost"]), int(row["crypto"]) + amount, amount)
        await _add_basis(db, user_id, cost=-share)
        return share

    async def transfer_crypto(self, sender_id: int, recipient_id: int, amount: int) -> None:
        """Move Flyxcoin from one member to another, along with what it cost.

        The cost goes with the coins so that sending them is never a profit or
        a loss, and passing them around cannot invent one.

        Args:
            sender_id: Member sending the coins.
            recipient_id: Member receiving them.
            amount: Coins to send. Must be positive.

        Raises:
            InsufficientFundsError: If the sender holds too few coins.
            ValueError: If ``amount`` is not positive.
        """
        if amount <= 0:
            msg = "transfer amount must be positive"
            raise ValueError(msg)

        async with self._transaction() as db:
            await self.ensure_account(sender_id)
            await self.ensure_account(recipient_id)
            cursor = await db.execute(
                "UPDATE bank SET crypto = crypto - ? WHERE user = ? AND crypto >= ?",
                (amount, sender_id, amount),
            )
            if cursor.rowcount == 0:
                raise InsufficientFundsError(
                    await self._read_column(db, sender_id, "crypto"), amount, "Flyxcoin"
                )
            await db.execute(
                "UPDATE bank SET crypto = crypto + ? WHERE user = ?", (amount, recipient_id)
            )
            await _add_basis(db, recipient_id, cost=await self._take_basis(db, sender_id, amount))

    async def steal(self, thief_id: int, victim_id: int, amount: int) -> int:
        """Move wallet cash from a victim to a thief, and pay out any bounty.

        Every bounty on the victim goes to the thief in the same transaction as
        the theft, so a robbery that is refused can never collect one.

        Args:
            thief_id: Member receiving the cash.
            victim_id: Member losing it.
            amount: Dollars to move. Must be positive.

        Returns:
            The bounty collected on top of the stolen cash, zero if none.

        Raises:
            InsufficientFundsError: If the victim's wallet is too small.
            ValueError: If ``amount`` is not positive.
        """
        if amount <= 0:
            msg = "stolen amount must be positive"
            raise ValueError(msg)

        async with self._transaction() as db:
            await self.ensure_account(thief_id)
            await self.ensure_account(victim_id)
            cursor = await db.execute(
                "UPDATE bank SET wallet = wallet - ? WHERE user = ? AND wallet >= ?",
                (amount, victim_id, amount),
            )
            if cursor.rowcount == 0:
                raise InsufficientFundsError(
                    await self._read_column(db, victim_id, "wallet"), amount
                )
            async with db.execute(
                "SELECT COALESCE(SUM(amount), 0) AS total FROM bounties WHERE target = ?",
                (victim_id,),
            ) as cursor:
                row = await cursor.fetchone()
            bounty = int(row["total"]) if row else 0
            await db.execute(
                "UPDATE bank SET wallet = wallet + ? WHERE user = ?", (amount + bounty, thief_id)
            )
            await db.execute("DELETE FROM bounties WHERE target = ?", (victim_id,))
            await _add_career(db, thief_id, robberies=1, bounties=1 if bounty else 0)
            await _raise_career(
                db, thief_id, cracked=await self._read_security_level(db, victim_id)
            )
            self._note("robbed", thief_id, amount + bounty, other_id=victim_id)
            return bounty

    async def post_bounty(self, poster_id: int, target_id: int, amount: int) -> int:
        """Pay for a bounty on a member out of the poster's bank.

        The fee from :func:`flyconomy.economy.bounty_fee` is destroyed and the
        rest waits on the target until a robbery against them lands. Bounties
        from different posters stack.

        Args:
            poster_id: Member paying for the bounty.
            target_id: Member the bounty is on.
            amount: Dollars the poster pays, fee included.

        Returns:
            The whole bounty now on the target.

        Raises:
            InsufficientFundsError: If the poster's bank cannot cover it.
        """
        posted = amount - economy.bounty_fee(amount)
        async with self._transaction() as db:
            await self.ensure_account(poster_id)
            cursor = await db.execute(
                "UPDATE bank SET bank = bank - ? WHERE user = ? AND bank >= ?",
                (amount, poster_id, amount),
            )
            if cursor.rowcount == 0:
                raise InsufficientFundsError(
                    await self._read_column(db, poster_id, "bank"), amount, "bank funds"
                )
            await db.execute(
                "INSERT INTO bounties (target, poster, amount) VALUES (?, ?, ?) "
                "ON CONFLICT (target, poster) DO UPDATE SET amount = amount + excluded.amount",
                (target_id, poster_id, posted),
            )
            async with db.execute(
                "SELECT SUM(amount) AS total FROM bounties WHERE target = ?", (target_id,)
            ) as total:
                row = await total.fetchone()
            return int(row["total"]) if row else posted

    async def bounty_total(self) -> int:
        """Return every dollar waiting on a bounty, across all targets."""
        async with self._reader.execute(
            "SELECT COALESCE(SUM(amount), 0) AS total FROM bounties"
        ) as cursor:
            row = await cursor.fetchone()
        return int(row["total"]) if row else 0

    async def top_bounties(self, limit: int = economy.LEADERBOARD_SIZE) -> list[LeaderboardEntry]:
        """Return the members with the largest bounties on them, largest first."""
        async with self._reader.execute(
            "SELECT target, SUM(amount) AS total FROM bounties GROUP BY target "
            "ORDER BY total DESC, target ASC LIMIT ?",
            (limit,),
        ) as cursor:
            rows = await cursor.fetchall()
        return [LeaderboardEntry(user_id=row["target"], amount=row["total"]) for row in rows]

    async def pay(
        self,
        sender_id: int,
        recipient_id: int,
        split: economy.TransferSplit,
        *,
        creator_id: int | None = None,
    ) -> None:
        """Move taxed bank cash from one member to another in one transaction.

        All four legs -- the debit, the credit, the pot, and the creator's cut
        -- settle together, so the tax can never be collected on a transfer that
        was refused, and the recipient can never be paid without it.

        Args:
            sender_id: Member sending the money.
            recipient_id: Member receiving it.
            split: How the transfer divides, from
                :func:`flyconomy.economy.split_transfer`.
            creator_id: Bank account credited with the creator's half of the
                tax. ``None`` destroys that half instead, which is how the
                casino's creator tax already behaves when it is unconfigured.

        Raises:
            InsufficientFundsError: If the sender's bank balance is too small.
        """
        async with self._transaction() as db:
            await self.ensure_account(sender_id)
            await self.ensure_account(recipient_id)
            cursor = await db.execute(
                "UPDATE bank SET bank = bank - ? WHERE user = ? AND bank >= ?",
                (split.amount, sender_id, split.amount),
            )
            if cursor.rowcount == 0:
                raise InsufficientFundsError(
                    await self._read_column(db, sender_id, "bank"), split.amount
                )
            await db.execute(
                "UPDATE bank SET bank = bank + ? WHERE user = ?", (split.net, recipient_id)
            )
            if split.pot_share > 0:
                await db.execute(
                    "UPDATE lottery SET pot = pot + ? WHERE id = 1", (split.pot_share,)
                )
            if creator_id is not None and split.creator_share > 0:
                await self.ensure_account(creator_id)
                await db.execute(
                    "UPDATE bank SET bank = bank + ? WHERE user = ?",
                    (split.creator_share, creator_id),
                )
        self._note("paid", sender_id, split.net, other_id=recipient_id)

    # --------------------------------------------------------------- guide --

    async def guide_posts(self) -> tuple[GuidePost, ...]:
        """Return the published guide messages, in channel order.

        Returns:
            One row per section the bot has posted, ordered by position.
        """
        async with self._reader.execute(
            "SELECT position, channel, message, checksum FROM guide ORDER BY position"
        ) as cursor:
            rows = await cursor.fetchall()
        return tuple(
            GuidePost(
                position=int(row["position"]),
                channel_id=int(row["channel"]),
                message_id=int(row["message"]),
                checksum=str(row["checksum"]),
            )
            for row in rows
        )

    async def record_guide_post(self, post: GuidePost) -> None:
        """Remember one published section, replacing any row at that position.

        Args:
            post: The message that was just sent or edited.
        """
        async with self._transaction() as db:
            await db.execute(
                "INSERT INTO guide (position, channel, message, checksum) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(position) DO UPDATE SET "
                "channel = excluded.channel, message = excluded.message, "
                "checksum = excluded.checksum",
                (post.position, post.channel_id, post.message_id, post.checksum),
            )

    async def clear_guide_posts(self) -> None:
        """Forget every published guide message, without deleting any."""
        async with self._transaction() as db:
            await db.execute("DELETE FROM guide")

    async def buy_miner_upgrade(self, user_id: int) -> tuple[int, int] | None:
        """Charge a member's bank balance and raise their miner one level.

        Priced inside the transaction from the level the row holds, exactly as
        :meth:`buy_security_upgrade` is: a caller-supplied price let racing
        upgrades all pay the level-0 price and climb past the maximum.

        Args:
            user_id: The member's Discord snowflake.

        Returns:
            The new level and the dollars charged, or ``None`` when the miner
            is already at :data:`economy.MAX_MINER_LEVEL` or above. Nothing is
            charged in that case.

        Raises:
            InsufficientFundsError: If the bank balance is too small.
        """
        async with self._transaction() as db:
            await self.ensure_account(user_id)
            level = await self._read_column(db, user_id, "miner")
            cost = economy.upgrade_cost(level)
            if cost is None:
                return None

            cursor = await db.execute(
                "UPDATE bank SET bank = bank - ?, miner = miner + 1 WHERE user = ? AND bank >= ?",
                (cost, user_id, cost),
            )
            if cursor.rowcount == 0:
                raise InsufficientFundsError(await self._read_column(db, user_id, "bank"), cost)
            return level + 1, cost

    async def buy_security_upgrade(self, user_id: int) -> tuple[int, int] | None:
        """Charge a member's bank balance and raise their wallet security a level.

        The price is looked up inside the transaction, from the level the row
        actually holds, rather than taken from the caller. Two upgrades racing
        each other therefore pay one level's price each instead of both paying
        the cheaper one, the same way ``buy_crypto`` quotes the Flyxcoin price
        at commit time rather than at the moment the command was typed.

        Args:
            user_id: The member's Discord snowflake.

        Returns:
            The new level and the dollars charged, or ``None`` when security is
            already at :data:`economy.MAX_SECURITY_LEVEL`. Nothing is charged in
            that case.

        Raises:
            InsufficientFundsError: If the bank balance is too small.
        """
        async with self._transaction() as db:
            await self.ensure_account(user_id)
            level = await self._read_security_level(db, user_id)
            cost = economy.security_cost(level)
            if cost is None:
                return None

            cursor = await db.execute(
                "UPDATE bank SET bank = bank - ? WHERE user = ? AND bank >= ?",
                (cost, user_id, cost),
            )
            if cursor.rowcount == 0:
                raise InsufficientFundsError(await self._read_column(db, user_id, "bank"), cost)

            # The insert path is only reached at level 0, so the seeded 1 and
            # the incremented level are the same number by two routes.
            await db.execute(
                "INSERT INTO security (user, level) VALUES (?, 1) "
                "ON CONFLICT(user) DO UPDATE SET level = level + 1",
                (user_id,),
            )
            return level + 1, cost

    @staticmethod
    async def _read_security_level(db: aiosqlite.Connection, user_id: int) -> int:
        """Return a member's wallet security level, where no row means zero."""
        async with db.execute("SELECT level FROM security WHERE user = ?", (user_id,)) as cursor:
            row = await cursor.fetchone()
        return int(row["level"]) if row is not None else 0

    async def buy_crypto(self, user_id: int, amount: int, day: str, cap: int) -> int:
        """Exchange bank dollars for Flyxcoin at the live market price.

        The day's buying limit is checked and recorded inside the same
        transaction that moves the money, so two purchases racing each other
        cannot both pass the check and leave the member over the cap. The limit
        is checked *before* the debit, so a refused purchase costs nothing --
        the same contract ``Gambling._stake`` keeps for the table limit.

        Args:
            user_id: The member's Discord snowflake.
            amount: Coins to buy. Must be positive.
            day: Calendar day the purchase counts against, ``YYYY-MM-DD`` in the
                bot's timezone.
            cap: The most the member may buy across ``day``.

        Returns:
            The dollar cost that was charged.

        Raises:
            DailyBuyLimitError: If the purchase would exceed the day's limit.
            InsufficientFundsError: If the bank balance is too small.
            ValueError: If ``amount`` is not positive.
        """
        if amount <= 0:
            msg = "purchase amount must be positive"
            raise ValueError(msg)

        async with self._transaction() as db:
            await self.ensure_account(user_id)

            async with db.execute(
                "SELECT coins FROM flx_purchases WHERE day = ? AND user = ?", (day, user_id)
            ) as cursor:
                row = await cursor.fetchone()
            bought = int(row["coins"]) if row is not None else 0
            remaining = economy.flx_buy_allowance(bought, cap)
            if amount > remaining:
                raise DailyBuyLimitError(amount, remaining, cap)

            cost = economy.flx_cost(amount, await self._read_flx_price(db))
            cursor = await db.execute(
                "UPDATE bank SET bank = bank - ?, crypto = crypto + ? WHERE user = ? AND bank >= ?",
                (cost, amount, user_id, cost),
            )
            if cursor.rowcount == 0:
                raise InsufficientFundsError(await self._read_column(db, user_id, "bank"), cost)

            await db.execute(
                "INSERT INTO flx_purchases (day, user, coins) VALUES (?, ?, ?) "
                "ON CONFLICT(day, user) DO UPDATE SET coins = coins + excluded.coins",
                (day, user_id, amount),
            )
            await _add_basis(db, user_id, cost=cost)
        self._note("bought", user_id, amount)
        return cost

    async def sell_crypto(self, user_id: int, amount: int) -> int:
        """Exchange Flyxcoin for bank dollars at the live market price.

        Args:
            user_id: The member's Discord snowflake.
            amount: Coins to sell. Must be positive.

        Returns:
            The dollar amount credited to the bank.

        Raises:
            InsufficientFundsError: If the member holds too few coins.
            ValueError: If ``amount`` is not positive.
        """
        if amount <= 0:
            msg = "sale amount must be positive"
            raise ValueError(msg)

        async with self._transaction() as db:
            await self.ensure_account(user_id)
            proceeds = economy.flx_cost(amount, await self._read_flx_price(db))
            cursor = await db.execute(
                "UPDATE bank SET crypto = crypto - ?, bank = bank + ? "
                "WHERE user = ? AND crypto >= ?",
                (amount, proceeds, user_id, amount),
            )
            if cursor.rowcount == 0:
                raise InsufficientFundsError(
                    await self._read_column(db, user_id, "crypto"), amount, "Flyxcoin"
                )
            cost = await self._take_basis(db, user_id, amount)
            await _add_basis(db, user_id, realized=proceeds - cost)
        self._note("sold", user_id, amount)
        return proceeds

    async def set_miner_level(self, user_id: int, level: int) -> None:
        """Set a member's miner level outright. Used by owner-only commands."""
        async with self._transaction() as db:
            await self.ensure_account(user_id)
            await db.execute("UPDATE bank SET miner = ? WHERE user = ?", (level, user_id))

    # ------------------------------------------------------------- lottery --

    async def pay_daily_interest(self, day: str, cap: int) -> DailyPayout | None:
        """Pay one day's interest to every account, at most once per day.

        Idempotency is the whole point of this method, and it is enforced by
        the primary key on ``daily_payouts`` rather than by a check in Python:
        the insert either claims the day or raises, inside the same transaction
        that moves the money. A restart seconds after the scheduled tick, or a
        loop that somehow fires twice, therefore cannot pay a second time.

        Every credit is a relative ``bank = bank + ?`` update, and the amount
        comes from :func:`economy.daily_payout` rather than from SQL, so the
        rule stays in one testable place.

        Args:
            day: The calendar day to pay, ``YYYY-MM-DD`` in the bot's timezone.
            cap: Ceiling on one account's payout.

        Returns:
            What was paid, or ``None`` if this day had already been paid.
        """
        async with self._transaction() as db:
            async with db.execute("SELECT 1 FROM daily_payouts WHERE day = ?", (day,)) as cursor:
                if await cursor.fetchone() is not None:
                    return None

            async with db.execute("SELECT user, bank FROM bank") as cursor:
                rows = await cursor.fetchall()

            payments = [
                (payout, int(row["user"]))
                for row in rows
                if (payout := economy.daily_payout(int(row["bank"]), cap)) > 0
            ]
            if payments:
                await db.executemany("UPDATE bank SET bank = bank + ? WHERE user = ?", payments)

            total = sum(payout for payout, _ in payments)
            await db.execute(
                "INSERT INTO daily_payouts (day, accounts, total) VALUES (?, ?, ?)",
                (day, len(payments), total),
            )
            return DailyPayout(day=day, accounts=len(payments), total=total)

    # ------------------------------------------------------------- lottery --

    async def lottery_state(self) -> LotteryState:
        """Return the pot, the open draw number, and how many have entered."""
        async with self._reader.execute("SELECT pot, draw FROM lottery WHERE id = 1") as cursor:
            row = await cursor.fetchone()
        if row is None:  # pragma: no cover - migration 3 guarantees the row
            return LotteryState(pot=0, draw=1, entrants=0)

        async with self._reader.execute(
            "SELECT COUNT(*) AS n FROM lottery_entries WHERE draw = ?", (row["draw"],)
        ) as cursor:
            count = await cursor.fetchone()
        return LotteryState(
            pot=int(row["pot"]),
            draw=int(row["draw"]),
            entrants=int(count["n"]) if count else 0,
        )

    async def add_to_pot(self, amount: int) -> int:
        """Add the house's take to the pot. A player win never removes from it.

        The caller passes a signed figure (negative when the player won), but
        only a positive contribution is ever applied — a player win is not
        clawed back out of the pot.

        Args:
            amount: Dollars to add. Zero or negative amounts are ignored.

        Returns:
            The pot after the change.
        """
        async with self._transaction() as db:
            if amount > 0:
                await db.execute("UPDATE lottery SET pot = pot + ? WHERE id = 1", (amount,))
            async with db.execute("SELECT pot FROM lottery WHERE id = 1") as cursor:
                row = await cursor.fetchone()
            return int(row["pot"]) if row else 0

    async def set_pot(self, amount: int) -> int:
        """Overwrite the pot, for the owner to undo a pot that grew by abuse.

        The one write that sets the pot outright instead of adding to it. That
        is safe only because it is an owner action: nothing a member does
        reaches it, so "only a draw takes money out" still holds for members.

        Args:
            amount: The new pot, in dollars. Must not be negative.

        Returns:
            The pot as it stood before the change.

        Raises:
            ValueError: If ``amount`` is negative.
        """
        if amount < 0:
            msg = "the pot cannot be negative"
            raise ValueError(msg)
        async with self._transaction() as db:
            async with db.execute("SELECT pot FROM lottery WHERE id = 1") as cursor:
                row = await cursor.fetchone()
            await db.execute("UPDATE lottery SET pot = ? WHERE id = 1", (amount,))
            return int(row["pot"]) if row else 0

    async def enter_lottery(self, user_id: int, price: int) -> bool:
        """Buy this member's single entry into the open draw.

        The charge, the entry, and the pot all move in one transaction, so a
        member cannot be charged without being entered.

        Args:
            user_id: The member entering.
            price: Cost of the entry, charged to the bank balance.

        Returns:
            ``True`` if the entry was recorded, ``False`` if the member had
            already entered this draw.

        Raises:
            InsufficientFundsError: If the bank balance cannot cover the price.
        """
        async with self._transaction() as db:
            await self.ensure_account(user_id)
            async with db.execute("SELECT draw FROM lottery WHERE id = 1") as cursor:
                row = await cursor.fetchone()
            draw = int(row["draw"]) if row else 1

            async with db.execute(
                "SELECT 1 FROM lottery_entries WHERE draw = ? AND user = ?", (draw, user_id)
            ) as cursor:
                if await cursor.fetchone() is not None:
                    return False

            cursor = await db.execute(
                "UPDATE bank SET bank = bank - ? WHERE user = ? AND bank >= ?",
                (price, user_id, price),
            )
            if cursor.rowcount == 0:
                raise InsufficientFundsError(await self._read_column(db, user_id, "bank"), price)

            await db.execute(
                "INSERT INTO lottery_entries (draw, user) VALUES (?, ?)", (draw, user_id)
            )
            # Ticket money is redistributed, never destroyed.
            await db.execute("UPDATE lottery SET pot = pot + ? WHERE id = 1", (price,))
            return True

    async def lottery_entrants(self) -> list[int]:
        """Return everyone entered in the open draw."""
        state = await self.lottery_state()
        async with self._reader.execute(
            "SELECT user FROM lottery_entries WHERE draw = ? ORDER BY user", (state.draw,)
        ) as cursor:
            rows = await cursor.fetchall()
        return [int(row["user"]) for row in rows]

    async def award_lottery(self, winner_id: int) -> int:
        """Pay the pot to a winner and open the next draw.

        Args:
            winner_id: The member who won.

        Returns:
            The dollars paid, credited to the winner's bank balance.
        """
        async with self._transaction() as db:
            async with db.execute("SELECT pot, draw FROM lottery WHERE id = 1") as cursor:
                row = await cursor.fetchone()
            pot = int(row["pot"]) if row else 0
            draw = int(row["draw"]) if row else 1

            await self.ensure_account(winner_id)
            if pot:
                await db.execute("UPDATE bank SET bank = bank + ? WHERE user = ?", (pot, winner_id))
            await _add_career(db, winner_id, lottery_wins=1)
            self._note("lottery", winner_id, pot)
            await db.execute("DELETE FROM lottery_entries WHERE draw = ?", (draw,))
            await db.execute("UPDATE lottery SET pot = 0, draw = draw + 1 WHERE id = 1")
            return pot

    async def roll_over_lottery(self) -> int:
        """Open the next draw without paying out, keeping the pot.

        Returns:
            The pot carried forward.
        """
        async with self._transaction() as db:
            async with db.execute("SELECT pot, draw FROM lottery WHERE id = 1") as cursor:
                row = await cursor.fetchone()
            draw = int(row["draw"]) if row else 1
            await db.execute("DELETE FROM lottery_entries WHERE draw = ?", (draw,))
            await db.execute("UPDATE lottery SET draw = draw + 1 WHERE id = 1")
            return int(row["pot"]) if row else 0

    # ------------------------------------------------------------- jackpot --

    async def jackpot_state(self) -> JackpotState:
        """Return the open round and everyone who has anted into it."""
        async with self._reader.execute("SELECT round FROM jackpot WHERE id = 1") as cursor:
            row = await cursor.fetchone()
        if row is None:  # pragma: no cover - migration 5 guarantees the row
            return JackpotState(round_number=1, entries=())

        round_number = int(row["round"])
        async with self._reader.execute(
            "SELECT user, amount FROM jackpot_entries WHERE round = ? ORDER BY rowid",
            (round_number,),
        ) as cursor:
            rows = await cursor.fetchall()
        return JackpotState(
            round_number=round_number,
            entries=tuple(jackpot.Entry(int(r["user"]), int(r["amount"])) for r in rows),
        )

    async def enter_jackpot(self, user_id: int, amount: int) -> bool:
        """Ante this member into the open round.

        The debit and the entry move in one transaction, so a member cannot be
        charged without being entered, and the pot is always exactly the sum of
        what its entrants paid in.

        One ante per member per round, enforced by the entries table's primary
        key. Topping an ante up would let a member stake past the table limit
        one command at a time, so a second ante is refused rather than added.

        Args:
            user_id: The member entering.
            amount: Dollars to ante, charged to the wallet. Must be positive.

        Returns:
            ``True`` if the ante was recorded, ``False`` if the member was
            already in this round.

        Raises:
            InsufficientFundsError: If the wallet cannot cover the ante.
            ValueError: If ``amount`` is not positive.
        """
        if amount <= 0:
            msg = "an ante must be positive"
            raise ValueError(msg)

        async with self._transaction() as db:
            await self.ensure_account(user_id)
            round_number = await self._read_jackpot_round(db)

            async with db.execute(
                "SELECT 1 FROM jackpot_entries WHERE round = ? AND user = ?",
                (round_number, user_id),
            ) as cursor:
                if await cursor.fetchone() is not None:
                    return False

            cursor = await db.execute(
                "UPDATE bank SET wallet = wallet - ? WHERE user = ? AND wallet >= ?",
                (amount, user_id, amount),
            )
            if cursor.rowcount == 0:
                raise InsufficientFundsError(await self._read_column(db, user_id, "wallet"), amount)

            await db.execute(
                "INSERT INTO jackpot_entries (round, user, amount) VALUES (?, ?, ?)",
                (round_number, user_id, amount),
            )
            return True

    async def award_jackpot(self, winner_id: int, *, cut: int) -> int:
        """Pay the pot to a winner and open the next round.

        The pot is re-read inside the transaction rather than trusted from the
        caller, so the payout is exactly what the entries hold. The caller must
        have closed the round to further antes first; see
        :data:`flyconomy.jackpot.HOUSE_CUT` for how ``cut`` is priced.

        Args:
            winner_id: The member who won.
            cut: Dollars the house keeps, withheld from the payout.

        Returns:
            The dollars paid, credited to the winner's wallet.

        Raises:
            ValueError: If ``cut`` is negative or larger than the pot.
        """
        async with self._transaction() as db:
            round_number = await self._read_jackpot_round(db)
            pot = await self._read_jackpot_pot(db, round_number)
            if not 0 <= cut <= pot:
                msg = f"a cut of {cut} does not fit a pot of {pot}"
                raise ValueError(msg)

            paid = pot - cut
            await self.ensure_account(winner_id)
            if paid:
                await db.execute(
                    "UPDATE bank SET wallet = wallet + ? WHERE user = ?", (paid, winner_id)
                )
            await _add_career(db, winner_id, jackpot_wins=1)
            self._note("jackpot", winner_id, paid)
            await db.execute("DELETE FROM jackpot_entries WHERE round = ?", (round_number,))
            await db.execute("UPDATE jackpot SET round = round + 1 WHERE id = 1")
            return paid

    async def refund_jackpot(self) -> list[jackpot.Entry]:
        """Hand every ante in the open round back and open the next one.

        Used both for a round that closed without enough entrants to draw and
        on startup, where an open round can only be one a restart interrupted:
        the money is real, but the timer that would have drawn it is gone.

        Returns:
            What was refunded, empty when there was no open round.
        """
        async with self._transaction() as db:
            round_number = await self._read_jackpot_round(db)
            async with db.execute(
                "SELECT user, amount FROM jackpot_entries WHERE round = ? ORDER BY rowid",
                (round_number,),
            ) as cursor:
                rows = await cursor.fetchall()
            if not rows:
                return []

            entries = [jackpot.Entry(int(row["user"]), int(row["amount"])) for row in rows]
            for entry in entries:
                await db.execute(
                    "UPDATE bank SET wallet = wallet + ? WHERE user = ?",
                    (entry.amount, entry.user_id),
                )
            await db.execute("DELETE FROM jackpot_entries WHERE round = ?", (round_number,))
            await db.execute("UPDATE jackpot SET round = round + 1 WHERE id = 1")
            return entries

    @staticmethod
    async def _read_jackpot_round(db: aiosqlite.Connection) -> int:
        """Read the open round number on the given connection."""
        async with db.execute("SELECT round FROM jackpot WHERE id = 1") as cursor:
            row = await cursor.fetchone()
        return int(row["round"]) if row else 1

    @staticmethod
    async def _read_jackpot_pot(db: aiosqlite.Connection, round_number: int) -> int:
        """Read what a round's entries add up to, on the given connection."""
        async with db.execute(
            "SELECT COALESCE(SUM(amount), 0) AS pot FROM jackpot_entries WHERE round = ?",
            (round_number,),
        ) as cursor:
            row = await cursor.fetchone()
        return int(row["pot"]) if row else 0

    # -------------------------------------------------------------- escrow --

    async def open_escrow(
        self, game: str, first_user: int, second_user: int, stake: int
    ) -> EscrowHold:
        """Take an equal stake from two members and hold it for one match.

        Both debits and the hold move in one transaction, so a match can never
        start with only one stake taken, and the money is recorded where a
        restart can find it -- the match itself lives in memory, so a hold with
        nothing left to settle it is exactly what the startup refund looks for.

        Args:
            game: Which game is holding the stakes, recorded for diagnostics.
            first_user: One player.
            second_user: The other. Must not be the same member.
            stake: Dollars taken from each, charged to the wallet.

        Returns:
            The hold, whose ``hold_id`` settles or refunds it later.

        Raises:
            InsufficientFundsError: If either wallet cannot cover the stake.
                Neither is charged in that case.
            ValueError: If the stake is not positive, or both players are the
                same member.
        """
        if stake <= 0:
            msg = "a stake must be positive"
            raise ValueError(msg)
        if first_user == second_user:
            msg = "a match needs two different players"
            raise ValueError(msg)

        async with self._transaction() as db:
            for user_id in (first_user, second_user):
                await self.ensure_account(user_id)
                cursor = await db.execute(
                    "UPDATE bank SET wallet = wallet - ? WHERE user = ? AND wallet >= ?",
                    (stake, user_id, stake),
                )
                if cursor.rowcount == 0:
                    # The transaction rolls back, so the other player's stake
                    # is not taken either.
                    raise InsufficientFundsError(
                        await self._read_column(db, user_id, "wallet"), stake
                    )

            cursor = await db.execute(
                "INSERT INTO escrow (game, first_user, second_user, stake) VALUES (?, ?, ?, ?)",
                (game, first_user, second_user, stake),
            )
            hold_id = cursor.lastrowid
            assert hold_id is not None  # noqa: S101 - sqlite always assigns one
            return EscrowHold(
                hold_id=hold_id,
                game=game,
                first_user=first_user,
                second_user=second_user,
                stake=stake,
            )

    async def settle_escrow(self, hold_id: int, *, winner_id: int, cut: int) -> int:
        """Pay a held pot to the winner and release the hold.

        Args:
            hold_id: The hold to settle.
            winner_id: The member who won. Must be one of the two players.
            cut: Dollars the house keeps, withheld from the payout.

        Returns:
            The dollars paid, credited to the winner's wallet, or ``0`` if the
            hold was already gone -- which means a purge voided the match while
            it was being played, and the stakes have already gone back.

        Raises:
            ValueError: If the cut does not fit the pot, or the winner was not
                one of the players.
        """
        async with self._transaction() as db:
            hold = await self._read_escrow(db, hold_id)
            if hold is None:
                return 0
            if winner_id not in (hold.first_user, hold.second_user):
                msg = f"{winner_id} did not play in hold {hold_id}"
                raise ValueError(msg)
            if not 0 <= cut <= hold.pot:
                msg = f"a cut of {cut} does not fit a pot of {hold.pot}"
                raise ValueError(msg)

            paid = hold.pot - cut
            await self.ensure_account(winner_id)
            if paid:
                await db.execute(
                    "UPDATE bank SET wallet = wallet + ? WHERE user = ?", (paid, winner_id)
                )
            await _add_career(db, winner_id, match_wins=1)
            await db.execute("DELETE FROM escrow WHERE id = ?", (hold_id,))
            return paid

    async def refund_escrow(self, hold_id: int) -> int:
        """Hand both stakes in a hold back and release it.

        Args:
            hold_id: The hold to refund.

        Returns:
            The stake returned to each player, or ``0`` if the hold was gone.
        """
        async with self._transaction() as db:
            hold = await self._read_escrow(db, hold_id)
            if hold is None:
                return 0
            await self._return_stakes(db, hold)
            await db.execute("DELETE FROM escrow WHERE id = ?", (hold_id,))
            return hold.stake

    async def refund_all_escrow(self) -> list[EscrowHold]:
        """Hand back every stake still held, and release every hold.

        Used at startup, where a hold can only belong to a match a restart
        interrupted: the stakes are real, but the board that would have decided
        them is gone.

        Returns:
            The holds that were refunded, empty when none were open.
        """
        async with self._transaction() as db:
            async with db.execute(
                "SELECT id, game, first_user, second_user, stake FROM escrow ORDER BY id"
            ) as cursor:
                rows = await cursor.fetchall()
            holds = [_escrow_from_row(row) for row in rows]
            for hold in holds:
                await self._return_stakes(db, hold)
            if holds:
                await db.execute("DELETE FROM escrow")
            return holds

    @staticmethod
    async def _read_escrow(db: aiosqlite.Connection, hold_id: int) -> EscrowHold | None:
        """Read one hold on the given connection, or ``None`` if it is gone."""
        async with db.execute(
            "SELECT id, game, first_user, second_user, stake FROM escrow WHERE id = ?",
            (hold_id,),
        ) as cursor:
            row = await cursor.fetchone()
        return _escrow_from_row(row) if row is not None else None

    async def _return_stakes(self, db: aiosqlite.Connection, hold: EscrowHold) -> None:
        """Credit both players their stake back, on the given connection."""
        for user_id in (hold.first_user, hold.second_user):
            await self.ensure_account(user_id)
            await db.execute(
                "UPDATE bank SET wallet = wallet + ? WHERE user = ?", (hold.stake, user_id)
            )

    # -------------------------------------------------------------- season --

    async def request_season_close(self, season: int, channel_id: int) -> bool:
        """Record that ``season`` should be closed at the next startup.

        Args:
            season: The season's year.
            channel_id: Where to report the outcome.

        Returns:
            ``False`` if that season is already closed or already waiting to be.
        """
        async with self._transaction() as db:
            cursor = await db.execute(
                "INSERT INTO seasons (season, channel) VALUES (?, ?) ON CONFLICT DO NOTHING",
                (season, channel_id),
            )
            return cursor.rowcount > 0

    async def season_requested(self, season: int) -> bool:
        """Return whether ``season`` is closed, or waiting to be."""
        async with self._reader.execute(
            "SELECT 1 FROM seasons WHERE season = ?", (season,)
        ) as cursor:
            return await cursor.fetchone() is not None

    async def take_season_close(self) -> PendingClose | None:
        """Take the request to close a season, if there is one, and forget it.

        Forgotten before anything is done about it, so the backup does not
        hold the request: restoring one that did would wipe the season again
        on the next start. If the close then fails, the owner asks again.
        """
        async with self._transaction() as db:
            async with db.execute(
                "SELECT season, channel FROM seasons WHERE closed IS NULL"
            ) as cursor:
                row = await cursor.fetchone()
            await db.execute("DELETE FROM seasons WHERE closed IS NULL")
        return PendingClose(int(row["season"]), int(row["channel"])) if row else None

    async def back_up(self, path: Path) -> None:
        """Write a complete copy of the database to ``path``, which must not exist.

        ``VACUUM INTO`` rather than a file copy, because recent writes live in
        the write-ahead log beside the database and a copy would miss them.
        """
        async with self._lock:
            await self._db.execute("VACUUM INTO ?", (str(path),))

    async def close_season(self, season: int, now: float) -> int:
        """Archive the final standings and wipe the economy for a new season.

        One transaction, so a crash leaves either the old season untouched or
        the new one ready, never a half-wiped economy.

        Money in play goes back to whoever put it up *before* the standings are
        taken, so nobody is ranked lower for having a bet, a tournament entry,
        or a bounty open. The lottery pot belongs to nobody and is destroyed;
        ``$closeseason`` runs a last draw first so that it is normally empty.

        Only call this before the cogs load. A board, match, or jackpot round
        still live in memory would rake last season's money into the new pot.

        Achievements, career stats, tournament results, and history all stay.
        So does ``daily_payouts``: it holds no balances, and clearing it would
        let today's interest be paid twice.

        Args:
            season: The season's year.
            now: Unix time, which becomes the start of the new season.

        Returns:
            How many accounts were archived.

        Raises:
            ValueError: If that season is already closed.
        """
        async with self._transaction() as db:
            claimed = await db.execute(
                "INSERT INTO seasons (season, closed, price) "
                "SELECT ?, ?, price FROM market WHERE id = 1 ON CONFLICT DO NOTHING",
                (season, now),
            )
            if claimed.rowcount == 0:
                msg = f"season {season} is already closed"
                raise ValueError(msg)

            # Each stake goes back to the balance that paid it.
            await db.execute(
                "UPDATE bank SET "
                "wallet = wallet"
                " + (SELECT COALESCE(SUM(amount), 0) FROM wagers w WHERE w.user = bank.user)"
                " + (SELECT COALESCE(SUM(amount), 0) FROM jackpot_entries j"
                "    WHERE j.user = bank.user)"
                " + (SELECT COALESCE(SUM(stake), 0) FROM escrow e"
                "    WHERE bank.user IN (e.first_user, e.second_user)), "
                "bank = bank"
                " + (SELECT COALESCE(SUM(fee), 0) FROM tournament_entries t"
                "    WHERE t.user = bank.user)"
                " + (SELECT COALESCE(SUM(amount), 0) FROM bounties o WHERE o.poster = bank.user)"
            )
            archived = await db.execute(
                "INSERT INTO season_standings "
                "(season, place, user, wallet, bank, crypto, miner, security, net_worth) "
                "SELECT ?, ROW_NUMBER() OVER (ORDER BY worth DESC, user), "
                "user, wallet, bank, crypto, miner, level, worth FROM ("
                "  SELECT b.*, COALESCE(s.level, 0) AS level, "
                "  b.wallet + b.bank + b.crypto * m.price AS worth "
                "  FROM bank b JOIN market m ON m.id = 1 LEFT JOIN security s ON s.user = b.user)",
                (season,),
            )
            for table in SEASON_TABLES:
                await db.execute(f"DELETE FROM {table}")  # noqa: S608 - names from a constant
            await db.execute("UPDATE lottery SET pot = 0")
            await db.execute(
                "UPDATE market SET price = ?, regime = 'calm', regime_ticks = 0",
                (economy.FLX_PRICE,),
            )
            return archived.rowcount

    async def closed_seasons(self) -> list[int]:
        """Return every closed season's year, newest first."""
        async with self._reader.execute(
            "SELECT season FROM seasons WHERE closed IS NOT NULL ORDER BY season DESC"
        ) as cursor:
            return [int(row["season"]) for row in await cursor.fetchall()]

    async def season_standings(
        self, season: int, limit: int = economy.LEADERBOARD_SIZE
    ) -> list[LeaderboardEntry]:
        """Return a closed season's final net worth ranking, richest first."""
        async with self._reader.execute(
            "SELECT user, net_worth FROM season_standings WHERE season = ? ORDER BY place LIMIT ?",
            (season, limit),
        ) as cursor:
            rows = await cursor.fetchall()
        return [LeaderboardEntry(int(row["user"]), int(row["net_worth"])) for row in rows]

    async def delete_account(self, user_id: int) -> bool:
        """Delete a member's account, on a moderator's behalf.

        This is the staff path, and it purges: the member's reset history goes
        with everything else, so a reset granted by a moderator restores the
        full starting stake. The member-facing path is :meth:`reset_account`,
        which deliberately keeps that history.

        Args:
            user_id: The member's Discord snowflake.

        Returns:
            ``True`` if a row was removed, ``False`` if there was nothing to delete.
        """
        return (await self.purge_user(user_id)).account

    async def reset_account(self, user_id: int, now: float) -> ResetOutcome:
        """Reset a member at their own request, seeding the fresh account.

        Never refused. Everything the member owns goes, exactly as a purge
        would take it, with two differences that are what make a free command
        safe:

        * The ``resets`` row survives, and is what the seed schedule counts.
          It is the one thing a member cannot reset by resetting, so a
          diminishing seed actually diminishes.
        * The new ``bank`` row is written here rather than left to
          :meth:`ensure_account`, which would seed the full
          :data:`economy.STARTING_BANK` on the member's very next command and
          quietly undo the schedule. A zero seed still writes a row.

        The stored count is the length of the *current* chain, not a lifetime
        total: a reset more than :data:`economy.RESET_CYCLE_SECONDS` after the
        last one starts a new chain and is seeded in full.

        The read and the write share one transaction, so two resets racing
        each other cannot both read the same chain length and be seeded alike.

        Args:
            user_id: The member's Discord snowflake.
            now: The current unix timestamp, injected so the chain can be
                tested without waiting a day.

        Returns:
            What the reset seeded, and what another one would.
        """
        async with self._transaction() as db:
            async with db.execute(
                "SELECT count, last_reset FROM resets WHERE user = ?", (user_id,)
            ) as cursor:
                row = await cursor.fetchone()
            recorded = int(row["count"]) if row else 0
            last_reset = float(row["last_reset"]) if row else None

            chained = economy.chained_resets(recorded, last_reset, now)
            seed = economy.reset_seed(chained)

            await self._purge_on(db, user_id)
            await db.execute(
                "INSERT INTO bank (wallet, bank, crypto, miner, user) VALUES (?, ?, 0, 0, ?)",
                (economy.STARTING_WALLET, seed, user_id),
            )
            await db.execute(
                "INSERT INTO resets (user, count, last_reset) VALUES (?, ?, ?) "
                "ON CONFLICT(user) DO UPDATE SET "
                "count = excluded.count, last_reset = excluded.last_reset",
                (user_id, chained + 1, now),
            )
            return ResetOutcome(
                resets=chained + 1,
                seed=seed,
                next_seed=economy.reset_seed(chained + 1),
                full_seed_in=economy.RESET_CYCLE_SECONDS,
            )

    async def purge_user(self, user_id: int) -> PurgeResult:
        """Remove every trace of a member from the database.

        A member lives in six tables: their balances in ``bank``, their wallet
        security level in ``security``, their self-reset history in ``resets``,
        one row in ``lottery_entries`` while a draw is open, one row in
        ``jackpot_entries`` while a jackpot round is, and one row in ``escrow``
        for each head-to-head match they are in the middle of. All of it goes,
        in one transaction, so a purge can never leave an entry behind that
        pays a pot into an account that no longer exists. The security row is
        not counted in the result: it holds no money, and a member who resets
        themselves should come back undefended rather than keep a level they no
        longer paid for. The reset history is not counted either, and is the
        one thing :meth:`reset_account` deliberately does *not* remove — a
        purge is a moderator wiping an id, so it forgives the schedule that a
        member resetting themselves has to live with.

        A match the purged member was playing is voided rather than forfeited,
        and their opponent's stake goes back: the stake belongs to a member who
        did nothing wrong, and there is no longer an account to award it
        against.

        Their balance history goes too, which a self-reset keeps: a reset is
        something the member did and belongs on the graph, while a purge is
        a moderator erasing an id.

        The day's Flyxcoin purchases go with the account, for the same reason
        the ``resets`` row does: this is the staff path, and a moderator undoing
        something is not a member working the schedule. ``reset_account`` shares
        ``_purge_on`` and therefore leaves both rows standing, so a self-reset
        cannot clear the day's buying limit and start it over.

        The lottery pot itself is untouched. Ticket money is redistributed
        rather than held per member, so refunding it here would mint the price
        of a ticket back out of the pot. A jackpot ante is the opposite: that
        pot is only ever the sum of its entries, so dropping the row takes the
        ante out of the pot along with the account that paid it, which is what
        happens to every other balance a purge deletes.

        Bounties on the purged member go back to the members who posted them,
        less the fee they already paid, since nobody can rob an account that no
        longer exists. A self-reset keeps them on the target instead: a bounty
        a member could clear by resetting would be no bounty at all. Bounties
        the purged member posted stay on their targets, because that money had
        already left their account.

        Args:
            user_id: The member's Discord snowflake. Not validated as a real
                Discord user — purging a bogus id is the point.

        Returns:
            What was deleted.
        """
        async with self._transaction() as db:
            async with db.execute(
                "SELECT poster, amount FROM bounties WHERE target = ?", (user_id,)
            ) as cursor:
                posted = list(await cursor.fetchall())
            for row in posted:
                await db.execute(
                    "UPDATE bank SET bank = bank + ? WHERE user = ?", (row["amount"], row["poster"])
                )
            await db.execute("DELETE FROM bounties WHERE target = ?", (user_id,))
            await db.execute("DELETE FROM resets WHERE user = ?", (user_id,))
            await db.execute("DELETE FROM flx_purchases WHERE user = ?", (user_id,))
            await db.execute("DELETE FROM balance_history WHERE user = ?", (user_id,))
            await db.execute("DELETE FROM career WHERE user = ?", (user_id,))
            await db.execute("DELETE FROM achievements WHERE user = ?", (user_id,))
            await db.execute("DELETE FROM season_standings WHERE user = ?", (user_id,))
            await db.execute("DELETE FROM titles WHERE user = ?", (user_id,))
            gone = [a for a in self.activity if user_id in (a.user_id, a.other_id)]
            for activity in gone:
                self.activity.remove(activity)
            return await self._purge_on(db, user_id)

    async def _purge_on(self, db: aiosqlite.Connection, user_id: int) -> PurgeResult:
        """Remove a member's balances and open entries on an open transaction.

        Shared by :meth:`purge_user` and :meth:`reset_account`, which differ
        only in what they do about the ``resets`` row this never touches.

        Args:
            db: The connection inside the caller's transaction.
            user_id: The member's Discord snowflake.

        Returns:
            What was deleted.
        """
        account = await db.execute("DELETE FROM bank WHERE user = ?", (user_id,))
        removed = account.rowcount > 0
        await db.execute("DELETE FROM security WHERE user = ?", (user_id,))
        await db.execute("DELETE FROM flx_basis WHERE user = ?", (user_id,))
        entries = await db.execute("DELETE FROM lottery_entries WHERE user = ?", (user_id,))
        antes = await db.execute("DELETE FROM jackpot_entries WHERE user = ?", (user_id,))
        await db.execute("DELETE FROM wagers WHERE user = ?", (user_id,))
        await db.execute("DELETE FROM tournament_entries WHERE user = ?", (user_id,))

        async with db.execute(
            "SELECT id, game, first_user, second_user, stake FROM escrow "
            "WHERE first_user = ? OR second_user = ?",
            (user_id, user_id),
        ) as cursor:
            held = list(await cursor.fetchall())
        for row in held:
            hold = _escrow_from_row(row)
            opponent = hold.second_user if hold.first_user == user_id else hold.first_user
            await self.ensure_account(opponent)
            await db.execute(
                "UPDATE bank SET wallet = wallet + ? WHERE user = ?", (hold.stake, opponent)
            )
            await db.execute("DELETE FROM escrow WHERE id = ?", (hold.hold_id,))

        return PurgeResult(
            account=removed,
            lottery_entries=max(entries.rowcount, 0),
            jackpot_entries=max(antes.rowcount, 0),
            escrow_holds=len(held),
        )


async def _add_basis(
    db: aiosqlite.Connection, user_id: int, *, cost: int = 0, realized: int = 0
) -> None:
    """Add to what a member's Flyxcoin cost, and to their profit on sales."""
    await db.execute(
        "INSERT INTO flx_basis (user, cost, realized) VALUES (?, ?, ?) "
        "ON CONFLICT (user) DO UPDATE SET "
        "cost = cost + excluded.cost, realized = realized + excluded.realized",
        (user_id, cost, realized),
    )


async def _add_career(db: aiosqlite.Connection, user_id: int, **amounts: int) -> None:
    """Add to a member's career counters on an open transaction. Zeroes are skipped."""
    for stat, amount in amounts.items():
        if amount:
            await db.execute(
                "INSERT INTO career (user, stat, value) VALUES (?, ?, ?) "
                "ON CONFLICT (user, stat) DO UPDATE SET value = value + excluded.value",
                (user_id, stat, amount),
            )


async def _raise_career(db: aiosqlite.Connection, user_id: int, **values: int) -> None:
    """Raise a member's career bests on an open transaction. Anything not above zero is skipped."""
    for stat, value in values.items():
        if value > 0:
            await db.execute(
                "INSERT INTO career (user, stat, value) VALUES (?, ?, ?) "
                "ON CONFLICT (user, stat) DO UPDATE SET value = MAX(value, excluded.value)",
                (user_id, stat, value),
            )


def _escrow_from_row(row: aiosqlite.Row) -> EscrowHold:
    """Build a hold from a row of the ``escrow`` table."""
    return EscrowHold(
        hold_id=int(row["id"]),
        game=str(row["game"]),
        first_user=int(row["first_user"]),
        second_user=int(row["second_user"]),
        stake=int(row["stake"]),
    )


# ------------------------------------------------------------- migrations ----


async def _migration_1_base_schema(db: aiosqlite.Connection) -> None:
    """Create the ``bank`` table.

    The DDL matches version 1 of the bot exactly, so this is a no-op against a
    database that the original single-file bot created.
    """
    await db.execute(
        "CREATE TABLE IF NOT EXISTS bank"
        "(wallet INTEGER, bank INTEGER, crypto INTEGER, miner INTEGER, user INTEGER)"
    )


async def _migration_2_unique_user(db: aiosqlite.Connection) -> None:
    """Give ``bank.user`` a unique index, merging any duplicate rows first.

    Version 1 had no uniqueness constraint, and its account-creation path could
    insert a second row for the same member. Duplicates are merged rather than
    dropped: cash and coins are summed and the highest miner level is kept, so
    nobody loses a balance. The index is what makes ``INSERT ... ON CONFLICT``
    and the ranked queries correct.
    """
    async with db.execute("SELECT user FROM bank GROUP BY user HAVING COUNT(*) > 1") as cursor:
        duplicates: Sequence[aiosqlite.Row] = list(await cursor.fetchall())

    for row in duplicates:
        user_id = row["user"]
        log.warning("Merging duplicate rows for user %s", user_id)
        async with db.execute(
            "SELECT COALESCE(SUM(wallet), 0) AS wallet, COALESCE(SUM(bank), 0) AS bank, "
            "COALESCE(SUM(crypto), 0) AS crypto, COALESCE(MAX(miner), 0) AS miner "
            "FROM bank WHERE user = ?",
            (user_id,),
        ) as merged_cursor:
            merged = await merged_cursor.fetchone()
        if merged is None:  # pragma: no cover - an aggregate always returns a row
            continue
        await db.execute("DELETE FROM bank WHERE user = ?", (user_id,))
        await db.execute(
            "INSERT INTO bank (wallet, bank, crypto, miner, user) VALUES (?, ?, ?, ?, ?)",
            (merged["wallet"], merged["bank"], merged["crypto"], merged["miner"], user_id),
        )

    # Rows written before this migration may hold NULL balances if the original
    # bot was interrupted mid-insert. Normalize them so arithmetic is safe.
    await db.execute(
        "UPDATE bank SET wallet = COALESCE(wallet, 0), bank = COALESCE(bank, 0), "
        "crypto = COALESCE(crypto, 0), miner = COALESCE(miner, 0)"
    )
    await db.execute("DELETE FROM bank WHERE user IS NULL")
    await db.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_bank_user ON bank(user)")


async def _migration_3_lottery(db: aiosqlite.Connection) -> None:
    """Add the lottery pot and its per-draw entries.

    The ``bank`` table is untouched. A season reset can empty these two tables
    without disturbing anything else.
    """
    await db.execute(
        "CREATE TABLE IF NOT EXISTS lottery ("
        "  id INTEGER PRIMARY KEY CHECK (id = 1),"
        "  pot INTEGER NOT NULL DEFAULT 0,"
        "  draw INTEGER NOT NULL DEFAULT 1"
        ")"
    )
    # One row, always. The CHECK above makes a second row impossible.
    await db.execute("INSERT OR IGNORE INTO lottery (id, pot, draw) VALUES (1, 0, 1)")

    # This primary key is what enforces one entry per member per draw, so equal
    # odds cannot be bought by entering twice.
    await db.execute(
        "CREATE TABLE IF NOT EXISTS lottery_entries ("
        "  draw INTEGER NOT NULL,"
        "  user INTEGER NOT NULL,"
        "  PRIMARY KEY (draw, user)"
        ")"
    )


async def _migration_4_market(db: aiosqlite.Connection) -> None:
    """Add the live Flyxcoin price, seeded at :data:`economy.FLX_PRICE`.

    One row, the same shape as ``lottery``. The ``bank`` table is untouched, so
    a season reset can empty this table without disturbing any balance.
    """
    await db.execute(
        "CREATE TABLE IF NOT EXISTS market ("
        "  id INTEGER PRIMARY KEY CHECK (id = 1),"
        "  price INTEGER NOT NULL"
        ")"
    )
    # One row, always. The CHECK above makes a second row impossible.
    await db.execute("INSERT OR IGNORE INTO market (id, price) VALUES (1, ?)", (economy.FLX_PRICE,))


async def _migration_5_jackpot(db: aiosqlite.Connection) -> None:
    """Add the player-funded jackpot round and its antes.

    The ``bank`` table is untouched. There is deliberately no pot column: a
    round's pot is the sum of its entries, so the money in play and the entries
    that own it cannot drift apart. A season reset can empty both tables
    without disturbing any balance.
    """
    await db.execute(
        "CREATE TABLE IF NOT EXISTS jackpot ("
        "  id INTEGER PRIMARY KEY CHECK (id = 1),"
        "  round INTEGER NOT NULL DEFAULT 1"
        ")"
    )
    # One row, always. The CHECK above makes a second row impossible.
    await db.execute("INSERT OR IGNORE INTO jackpot (id, round) VALUES (1, 1)")

    # This primary key is what enforces one ante per member per round, so the
    # table limit cannot be stepped past one top-up at a time.
    await db.execute(
        "CREATE TABLE IF NOT EXISTS jackpot_entries ("
        "  round INTEGER NOT NULL,"
        "  user INTEGER NOT NULL,"
        "  amount INTEGER NOT NULL CHECK (amount > 0),"
        "  PRIMARY KEY (round, user)"
        ")"
    )


async def _migration_6_escrow(db: aiosqlite.Connection) -> None:
    """Add the escrow that holds two stakes while a match is played.

    The ``bank`` table is untouched. Ids are ``AUTOINCREMENT`` rather than
    plain rowids so a settled hold's id is never handed to a later match: a
    view still holding a stale id can then only fail to find its hold, never
    settle somebody else's.
    """
    await db.execute(
        "CREATE TABLE IF NOT EXISTS escrow ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  game TEXT NOT NULL,"
        "  first_user INTEGER NOT NULL,"
        "  second_user INTEGER NOT NULL,"
        "  stake INTEGER NOT NULL CHECK (stake > 0)"
        ")"
    )


async def _migration_7_security(db: aiosqlite.Connection) -> None:
    """Add the wallet security level that defends against ``rob``.

    The ``bank`` table is untouched. The level lives here rather than beside
    ``miner`` because that table is inherited verbatim from version 1, and
    because a season reset should be able to clear everyone's defenses along
    with the balances they were protecting by emptying one table.

    A member with no row is level 0, so this migration writes no rows: every
    existing account is already correctly undefended.
    """
    await db.execute(
        "CREATE TABLE IF NOT EXISTS security ("
        "  user INTEGER PRIMARY KEY,"
        "  level INTEGER NOT NULL DEFAULT 0 CHECK (level >= 0)"
        ")"
    )


async def _migration_8_guide(db: aiosqlite.Connection) -> None:
    """Add the table that tracks the guide messages the bot has published.

    The ``bank`` table is untouched. Position is the primary key rather than
    the message id because position is what the bot looks a row up by, and
    because a section can outlive the message that carried it: a deleted
    message is replaced at the same position.

    An empty table means nothing has been posted yet, which is exactly the
    state a fresh install is in, so this migration writes no rows.
    """
    await db.execute(
        "CREATE TABLE IF NOT EXISTS guide ("
        "  position INTEGER PRIMARY KEY,"
        "  channel INTEGER NOT NULL,"
        "  message INTEGER NOT NULL,"
        "  checksum TEXT NOT NULL"
        ")"
    )


async def _migration_9_resets(db: aiosqlite.Connection) -> None:
    """Add the table that remembers how often a member has reset themselves.

    The ``bank`` table is untouched. This row is the only thing about a member
    that a self-reset does not delete, which is exactly what makes the seed
    schedule in ``economy.reset_seed`` enforceable: a count kept anywhere the
    reset itself clears would always read zero.

    An absent row means no resets, so this migration writes none: every
    existing member correctly starts on their first.
    """
    await db.execute(
        "CREATE TABLE IF NOT EXISTS resets ("
        "  user INTEGER PRIMARY KEY,"
        "  count INTEGER NOT NULL CHECK (count > 0),"
        "  last_reset REAL NOT NULL"
        ")"
    )


async def _migration_10_daily_payouts(db: aiosqlite.Connection) -> None:
    """Add the table that records which days' interest has already been paid.

    The ``bank`` table is untouched. The calendar day is the primary key, which
    is what makes the scheduled payout idempotent: the run claims the day and
    moves the money in one transaction, so a restart just after the tick cannot
    pay a second time. Storing a row per day rather than a single "last paid"
    cell also leaves the history readable, which is the only record of what the
    faucet actually issued now that no member claims it.

    An empty table means nothing has been paid yet. That is correct for a fresh
    install and for an upgrade alike: this migration writes no rows, so the
    first scheduled tick after the upgrade pays the first day.
    """
    await db.execute(
        "CREATE TABLE IF NOT EXISTS daily_payouts ("
        "  day TEXT PRIMARY KEY,"
        "  accounts INTEGER NOT NULL CHECK (accounts >= 0),"
        "  total INTEGER NOT NULL CHECK (total >= 0)"
        ")"
    )


async def _migration_11_market_regime(db: aiosqlite.Connection) -> None:
    """Add the market's regime and the per-member daily Flyxcoin buying ledger.

    The ``bank`` table is untouched. The regime lives on the existing ``market``
    row rather than in a table of its own because a tick moves the price and the
    regime together and they must never be read apart -- a price without the
    regime that produced it cannot be advanced correctly.

    Re-runnable in the way the rest of these are: SQLite has no
    ``ADD COLUMN IF NOT EXISTS``, so the columns are added only when
    ``table_info`` says they are missing, and a database that already has them
    is left alone.

    ``flx_purchases`` is keyed by day and member, so the daily buying cap is
    enforced by a row that exists rather than by anything held in memory -- the
    same reason ``daily_payouts`` is keyed by day. An empty table means nobody
    has bought anything today, which is the correct reading both for a fresh
    install and for an upgrade mid-season.
    """
    async with db.execute("PRAGMA table_info(market)") as cursor:
        columns = {row["name"] for row in await cursor.fetchall()}

    if "regime" not in columns:
        await db.execute("ALTER TABLE market ADD COLUMN regime TEXT NOT NULL DEFAULT 'calm'")
    if "regime_ticks" not in columns:
        await db.execute("ALTER TABLE market ADD COLUMN regime_ticks INTEGER NOT NULL DEFAULT 0")

    await db.execute(
        "CREATE TABLE IF NOT EXISTS flx_purchases ("
        "  day TEXT NOT NULL,"
        "  user INTEGER NOT NULL,"
        "  coins INTEGER NOT NULL CHECK (coins >= 0),"
        "  PRIMARY KEY (day, user)"
        ")"
    )


async def _migration_12_history(db: aiosqlite.Connection) -> None:
    """Add the price and balance history the dashboard graphs.

    The ``bank`` table is untouched. Nothing before this migration kept any
    history, so both tables start empty and the graphs begin on the day it runs.
    ``balance_history`` is keyed by time first because every read is a time
    range across all members; the one query by member is a moderator's purge.
    """
    await db.execute(
        "CREATE TABLE IF NOT EXISTS price_history ("
        "  at INTEGER PRIMARY KEY,"
        "  price INTEGER NOT NULL"
        ")"
    )
    await db.execute(
        "CREATE TABLE IF NOT EXISTS balance_history ("
        "  at INTEGER NOT NULL,"
        "  user INTEGER NOT NULL,"
        "  wallet INTEGER NOT NULL,"
        "  bank INTEGER NOT NULL,"
        "  crypto INTEGER NOT NULL,"
        "  PRIMARY KEY (at, user)"
        ") WITHOUT ROWID"
    )


async def _migration_13_wagers(db: aiosqlite.Connection) -> None:
    """Add the record of one-player stakes still in play on a board.

    The ``bank`` table is untouched. ``AUTOINCREMENT`` for the same reason as
    ``escrow``: a view holding a settled wager's id must never release a later
    one that reused it.
    """
    await db.execute(
        "CREATE TABLE IF NOT EXISTS wagers ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  user INTEGER NOT NULL,"
        "  amount INTEGER NOT NULL CHECK (amount > 0)"
        ")"
    )


async def _migration_14_bounties(db: aiosqlite.Connection) -> None:
    """Add the bounties members post on each other.

    The ``bank`` table is untouched. One row per poster and target, so a
    staff purge of the target can hand each poster back what they paid in.
    """
    await db.execute(
        "CREATE TABLE IF NOT EXISTS bounties ("
        "  target INTEGER NOT NULL,"
        "  poster INTEGER NOT NULL,"
        "  amount INTEGER NOT NULL CHECK (amount > 0),"
        "  PRIMARY KEY (target, poster)"
        ") WITHOUT ROWID"
    )


async def _migration_15_tournament(db: aiosqlite.Connection) -> None:
    """Add the weekly tournament's entries and its settled results.

    The ``bank`` table is untouched. Entries live only while their week is
    open and are deleted when it settles; the result row's primary key is what
    makes settling a week twice impossible, the same way ``daily_payouts``
    guards the interest.
    """
    await db.execute(
        "CREATE TABLE IF NOT EXISTS tournament_entries ("
        "  week TEXT NOT NULL,"
        "  user INTEGER NOT NULL,"
        "  fee INTEGER NOT NULL CHECK (fee > 0),"
        "  net INTEGER NOT NULL DEFAULT 0,"
        "  wagered INTEGER NOT NULL DEFAULT 0 CHECK (wagered >= 0),"
        "  joined REAL NOT NULL,"
        "  PRIMARY KEY (week, user)"
        ") WITHOUT ROWID"
    )
    await db.execute(
        "CREATE TABLE IF NOT EXISTS tournament_results ("
        "  week TEXT PRIMARY KEY,"
        "  winner INTEGER,"
        "  pot INTEGER NOT NULL,"
        "  paid INTEGER NOT NULL,"
        "  entrants INTEGER NOT NULL,"
        "  settled REAL NOT NULL"
        ")"
    )


async def _migration_16_achievements(db: aiosqlite.Connection) -> None:
    """Add lifetime career stats and the achievements they earn.

    The ``bank`` table is untouched. ``career`` is one row per member per
    stat rather than a column per stat, so a new counter needs no migration;
    a member with no row for a stat has a zero there.
    """
    await db.execute(
        "CREATE TABLE IF NOT EXISTS career ("
        "  user INTEGER NOT NULL,"
        "  stat TEXT NOT NULL,"
        "  value INTEGER NOT NULL,"
        "  PRIMARY KEY (user, stat)"
        ") WITHOUT ROWID"
    )
    await db.execute(
        "CREATE TABLE IF NOT EXISTS achievements ("
        "  user INTEGER NOT NULL,"
        "  key TEXT NOT NULL,"
        "  earned REAL NOT NULL,"
        "  PRIMARY KEY (user, key)"
        ") WITHOUT ROWID"
    )


async def _migration_17_seasons(db: aiosqlite.Connection) -> None:
    """Add closed seasons and their final standings.

    The ``bank`` table is untouched. A ``seasons`` row with no ``closed`` time
    is a close the owner has asked for that the next startup will carry out.
    """
    await db.execute(
        "CREATE TABLE IF NOT EXISTS seasons ("
        "  season INTEGER PRIMARY KEY,"
        "  channel INTEGER,"
        "  closed REAL,"
        "  price INTEGER"
        ")"
    )
    await db.execute(
        "CREATE TABLE IF NOT EXISTS season_standings ("
        "  season INTEGER NOT NULL,"
        "  place INTEGER NOT NULL,"
        "  user INTEGER NOT NULL,"
        "  wallet INTEGER NOT NULL,"
        "  bank INTEGER NOT NULL,"
        "  crypto INTEGER NOT NULL,"
        "  miner INTEGER NOT NULL,"
        "  security INTEGER NOT NULL,"
        "  net_worth INTEGER NOT NULL,"
        "  PRIMARY KEY (season, place)"
        ") WITHOUT ROWID"
    )


async def _migration_18_titles(db: aiosqlite.Connection) -> None:
    """Add the title each member wears beside their name.

    The ``bank`` table is untouched. The key names a badge or a season's
    trophy; what it says is worked out when it is shown.
    """
    await db.execute(
        "CREATE TABLE IF NOT EXISTS titles (user INTEGER PRIMARY KEY, key TEXT NOT NULL)"
    )


async def _migration_19_flx_basis(db: aiosqlite.Connection) -> None:
    """Add what each member's Flyxcoin cost, and their profit on what they sold.

    The ``bank`` table is untouched. What coins already held were bought for
    was never kept, so they count as bought now: their profit starts at zero
    rather than at their whole value.
    """
    await db.execute(
        "CREATE TABLE IF NOT EXISTS flx_basis ("
        "  user INTEGER PRIMARY KEY,"
        "  cost INTEGER NOT NULL,"
        "  realized INTEGER NOT NULL"
        ")"
    )
    await db.execute(
        "INSERT INTO flx_basis (user, cost, realized) "
        "SELECT b.user, b.crypto * m.price, 0 FROM bank b JOIN market m ON m.id = 1 "
        "WHERE b.crypto > 0 ON CONFLICT DO NOTHING"
    )


_MIGRATIONS: Final = {
    1: _migration_1_base_schema,
    2: _migration_2_unique_user,
    3: _migration_3_lottery,
    4: _migration_4_market,
    5: _migration_5_jackpot,
    6: _migration_6_escrow,
    7: _migration_7_security,
    8: _migration_8_guide,
    9: _migration_9_resets,
    10: _migration_10_daily_payouts,
    11: _migration_11_market_regime,
    12: _migration_12_history,
    13: _migration_13_wagers,
    14: _migration_14_bounties,
    15: _migration_15_tournament,
    16: _migration_16_achievements,
    17: _migration_17_seasons,
    18: _migration_18_titles,
    19: _migration_19_flx_basis,
}
