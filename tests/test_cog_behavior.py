"""Tests that exercise the command bodies against a real database.

The cogs are invoked through their callbacks with a stand-in context, so these
cover the branching each command does without needing a gateway connection.
"""

from __future__ import annotations

import random
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import discord
import pytest
from discord.ext import commands

from flyconomy import economy
from flyconomy.cogs.base import BaseCog
from flyconomy.cogs.economy import Economy
from flyconomy.cogs.gambling import Gambling
from flyconomy.cogs.market import Market
from flyconomy.cogs.mining import Mining
from flyconomy.config import Settings
from flyconomy.database import Database
from flyconomy.errors import InsufficientFundsError
from flyconomy.ratelimit import SlidingWindowLimiter
from tests.conftest import ALICE, BOB, CAROL


@dataclass
class FakeUser:
    """The parts of a member the commands actually touch."""

    id: int
    display_name: str = "Tester"
    bot: bool = False

    @property
    def mention(self) -> str:
        return f"<@{self.id}>"

    @property
    def display_avatar(self) -> Any:
        return type("Asset", (), {"url": "https://example.invalid/avatar.png"})()


@dataclass
class FakeCommand:
    """Records whether a command reset its own cooldown."""

    cooldown_reset: bool = False

    def reset_cooldown(self, _ctx: object) -> None:
        self.cooldown_reset = True


@dataclass
class FakeMessage:
    """A stand-in for the message a command posted, which a view later edits."""

    embed: Any = None
    view: Any = None
    edits: int = 0
    channel: Any = field(default_factory=lambda: FakeChannel())

    async def edit(self, *, embed: Any = None, view: Any = None) -> None:
        self.embed = embed
        self.view = view
        self.edits += 1


@dataclass
class FakeContext:
    """Captures what a command sent instead of talking to Discord."""

    author: FakeUser
    sent: list[str] = field(default_factory=list)
    embeds: list[Any] = field(default_factory=list)
    views: list[Any] = field(default_factory=list)
    command: FakeCommand = field(default_factory=FakeCommand)
    invoked_with: str | None = None

    async def send(
        self, content: str | None = None, *, embed: Any = None, view: Any = None, **_: Any
    ) -> FakeMessage:
        if content is not None:
            self.sent.append(content)
        if embed is not None:
            self.embeds.append(embed)
        if view is not None:
            self.views.append(view)
        return FakeMessage(embed=embed, view=view)

    @property
    def last(self) -> str:
        return self.sent[-1]

    @property
    def text(self) -> str:
        return " ".join(self.sent)


def _FakeResponse() -> Any:  # noqa: N802 - reads as the class it stands in for
    """A minimal stand-in for the HTTP response discord.py's errors carry."""
    return SimpleNamespace(status=403, reason="Forbidden")


class FakeBot:
    """The bot surface the cogs read: a database, settings, and a rate limiter."""

    def __init__(
        self,
        db: Database,
        settings: Settings,
        limiter: SlidingWindowLimiter | None = None,
        channels: dict[int, Any] | None = None,
        users: dict[int, Any] | None = None,
    ) -> None:
        self.db = db
        self.settings = settings
        self.limiter = limiter or SlidingWindowLimiter(
            rate=settings.rate_limit_actions, per=settings.rate_limit_seconds
        )
        self._channels = channels or {}
        self._users = users or {}
        self.presence: Any = None
        self.cogs: dict[str, Any] = {}

    def get_cog(self, name: str) -> Any:
        return self.cogs.get(name)

    def get_channel(self, channel_id: int) -> Any:
        return self._channels.get(channel_id)

    async def fetch_channel(self, channel_id: int) -> Any:
        # The gateway fallback in BaseCog.resolve_channel. Nothing here is
        # reachable over a network, so a cache miss is a miss for good.
        raise discord.InvalidData(f"no channel {channel_id}")

    async def change_presence(self, *, activity: Any) -> None:
        # The last thing a market tick does. Recorded rather than ignored so a
        # test can tell a tick that finished from one that died partway: the
        # tick swallows its own exceptions, so "no error" proves nothing.
        self.presence = activity

    def get_user(self, user_id: int) -> Any:
        return self._users.get(user_id)

    async def fetch_user(self, user_id: int) -> Any:
        # The gateway fallback in BaseCog.resolve_user, unreachable here for the
        # same reason fetch_channel is.
        raise discord.NotFound(_FakeResponse(), f"no user {user_id}")


#: Channel id the announcement tests configure. Any value works; it only has to
#: match the key in `FakeBot`'s channel map.
CHANNEL_ID = 555


class FakeChannel(discord.abc.Messageable):
    """A stand-in for an announcement channel.

    Subclasses ``Messageable`` so ``isinstance`` checks in the cog pass, with
    ``send`` overridden to avoid touching the gateway. Shared with
    tests/test_lottery.py, which announces through the same channel setting.
    """

    def __init__(self) -> None:
        self.embeds: list[object] = []
        # Text a view posts on its own, such as an achievement it awarded.
        self.sent: list[str] = []

    async def send(self, content: str | None = None, *, embed: object = None, **_: Any) -> Any:
        if content is not None:
            self.sent.append(content)
        if embed is not None:
            self.embeds.append(embed)


class FakeRecipient:
    """A stand-in for a member the bot DMs, such as the creator.

    Records what it was sent instead of touching the gateway. ``fails`` models
    the case that has to be survivable rather than exceptional: a bot may only
    DM someone who shares a guild with it and accepts DMs from server members,
    so a creator who has those closed refuses every DM forever.
    """

    def __init__(self, *, fails: bool = False) -> None:
        self.embeds: list[object] = []
        self._fails = fails

    async def send(self, *, embed: object) -> None:
        if self._fails:
            raise discord.Forbidden(_FakeResponse(), "cannot send messages to this user")
        self.embeds.append(embed)


def make_market(bot: FakeBot) -> Market:
    """Build the market cog without starting its price timer.

    `Market.__init__` starts a `tasks.loop`, which wants a gateway. The tick is
    driven directly in `TestMarketTick` instead. Same shape as `make_economy`.
    """
    cog = Market.__new__(Market)
    BaseCog.__init__(cog, bot)
    return cog


def make_economy(bot: FakeBot) -> Economy:
    """Build the economy cog without starting its daily interest timer.

    `Economy.__init__` starts a `tasks.loop`, which wants a gateway to wait on
    and a scheduled time to sleep until. Neither exists here, and none of these
    tests are about the schedule -- the payout itself is driven directly in
    `TestDailyInterest`. Same shape as `make_cog` in tests/test_lottery.py.
    """
    cog = Economy.__new__(Economy)
    BaseCog.__init__(cog, bot)
    return cog


@pytest.fixture
async def db(tmp_path: Path) -> AsyncIterator[Database]:
    database = await Database.connect(tmp_path / "bot.db")
    try:
        yield database
    finally:
        await database.close()


@pytest.fixture
def settings() -> Settings:
    return Settings(discord_token="placeholder")


@pytest.fixture
def ctx() -> FakeContext:
    return FakeContext(author=FakeUser(id=ALICE))


class ScriptedRandom(random.Random):
    """A random source with a predetermined result, to pin down one outcome.

    Anything not scripted falls through to real randomness.
    """

    def __init__(
        self,
        *,
        choice: Any = None,
        randint: int | None = None,
        sample: list[Any] | None = None,
    ) -> None:
        super().__init__()
        self._choice = choice
        self._randint = randint
        self._sample = sample

    def choice(self, seq: Any) -> Any:
        return super().choice(seq) if self._choice is None else self._choice

    def randint(self, a: int, b: int) -> int:
        return super().randint(a, b) if self._randint is None else self._randint

    def sample(self, population: Any, k: int, *, counts: Any = None) -> list[Any]:
        if self._sample is None:
            return super().sample(population, k, counts=counts)
        return self._sample[:k]


class CyclingRandom(random.Random):
    """A random source that returns scripted choices in order, then repeats.

    Slots call choice() once per reel, so this scripts a whole spin.
    """

    def __init__(self, *, choices: list[Any]) -> None:
        super().__init__()
        self._choices = choices
        self._index = 0

    def choice(self, seq: Any) -> Any:
        value = self._choices[self._index % len(self._choices)]
        self._index += 1
        return value


def _seeded(cog: Any, seed: int) -> Any:
    """Give a cog a deterministic random source."""
    cog.rng = random.Random(seed)
    return cog


class TestBanking:
    async def test_deposit_moves_the_named_amount(self, db, settings, ctx):
        cog = make_economy(FakeBot(db, settings))
        await db.add_wallet(ALICE, 500)

        await cog.deposit.callback(cog, ctx, 200)

        account = await db.get_account(ALICE)
        assert account.wallet == 300
        assert "200" in ctx.last

    async def test_deposit_defaults_to_the_whole_wallet(self, db, settings, ctx):
        cog = make_economy(FakeBot(db, settings))
        await db.add_wallet(ALICE, 750)

        await cog.deposit.callback(cog, ctx, None)

        account = await db.get_account(ALICE)
        assert account.wallet == 0
        assert account.bank == economy.STARTING_BANK + 750

    async def test_depositing_an_empty_wallet_explains_itself(self, db, settings, ctx):
        cog = make_economy(FakeBot(db, settings))

        await cog.deposit.callback(cog, ctx, None)

        assert "empty" in ctx.last.lower()

    async def test_depositing_more_than_you_hold_is_refused(self, db, settings, ctx):
        cog = make_economy(FakeBot(db, settings))
        await db.add_wallet(ALICE, 100)

        with pytest.raises(InsufficientFundsError):
            await cog.deposit.callback(cog, ctx, 101)

        assert (await db.get_account(ALICE)).wallet == 100

    async def test_withdraw_defaults_to_the_whole_bank(self, db, settings, ctx):
        cog = make_economy(FakeBot(db, settings))

        await cog.withdraw.callback(cog, ctx, None)

        account = await db.get_account(ALICE)
        assert account.bank == 0
        assert account.wallet == economy.STARTING_BANK


class TestNobodyGetsAnAccountByBeingNamed:
    # Every row in `bank` draws daily interest, so naming a bot or a bystander
    # must never open them one.
    async def test_looking_up_a_balance(self, db, settings, ctx):
        cog = make_economy(FakeBot(db, settings))

        await cog.balance.callback(cog, ctx, FakeUser(id=BOB))

        assert "does not have an account" in ctx.last
        assert await db.find_account(BOB) is None

    async def test_trying_to_rob_them(self, db, settings, ctx):
        cog = make_economy(FakeBot(db, settings))

        await cog.rob.callback(cog, ctx, FakeUser(id=BOB))

        assert await db.find_account(BOB) is None

    async def test_paying_a_bot(self, db, settings, ctx):
        cog = make_economy(FakeBot(db, settings))
        await db.add_bank(ALICE, 10_000)

        await cog.pay.callback(cog, ctx, FakeUser(id=BOB, bot=True), 1_000)

        assert "Bots" in ctx.last
        assert await db.find_account(BOB) is None


class TestPay:
    async def test_paying_credits_the_recipient_net_of_the_tax(self, db, settings, ctx):
        cog = make_economy(FakeBot(db, settings))
        await db.add_bank(ALICE, 10_000)

        await cog.pay.callback(cog, ctx, FakeUser(id=BOB), 1_000)

        assert (await db.get_account(ALICE)).bank == economy.STARTING_BANK + 9_000
        assert (await db.get_account(BOB)).bank == economy.STARTING_BANK + 950

    async def test_the_reply_names_both_the_amount_sent_and_the_tax(self, db, settings, ctx):
        cog = make_economy(FakeBot(db, settings))
        await db.add_bank(ALICE, 10_000)

        await cog.pay.callback(cog, ctx, FakeUser(id=BOB), 1_000)

        assert "$950" in ctx.last
        assert "$50" in ctx.last

    async def test_paying_yourself_is_refused(self, db, settings, ctx):
        cog = make_economy(FakeBot(db, settings))
        await db.add_bank(ALICE, 10_000)

        await cog.pay.callback(cog, ctx, FakeUser(id=ALICE), 1_000)

        assert "yourself" in ctx.last.lower()
        assert (await db.get_account(ALICE)).bank == economy.STARTING_BANK + 10_000

    async def test_paying_more_than_your_bank_holds_is_refused(self, db, settings, ctx):
        cog = make_economy(FakeBot(db, settings))

        with pytest.raises(InsufficientFundsError):
            await cog.pay.callback(cog, ctx, FakeUser(id=BOB), economy.STARTING_BANK + 100)

        assert (await db.get_account(ALICE)).bank == economy.STARTING_BANK
        assert await db.find_account(BOB) is None

    async def test_the_rate_comes_from_settings(self, db, ctx):
        settings = Settings(discord_token="placeholder", transfer_tax_rate=0.5)
        cog = make_economy(FakeBot(db, settings))
        await db.add_bank(ALICE, 10_000)

        await cog.pay.callback(cog, ctx, FakeUser(id=BOB), 1_000)

        assert (await db.get_account(BOB)).bank == economy.STARTING_BANK + 500

    async def test_the_creator_receives_half_the_tax_when_configured(self, db, ctx):
        settings = Settings(discord_token="placeholder", creator_tax_user_id=CAROL)
        cog = make_economy(FakeBot(db, settings))
        await db.add_bank(ALICE, 10_000)

        await cog.pay.callback(cog, ctx, FakeUser(id=BOB), 1_000)

        assert (await db.get_account(CAROL)).bank == economy.STARTING_BANK + 25
        assert (await db.lottery_state()).pot == 25


class TestResetMe:
    """A reset is free to run, but a run of them pays less every time.

    Resetting used to delete the account and let ``ensure_account`` seed the
    next command with the full starting bank, however often it was run. That
    paid more per hour than every other source in the game put together, which
    is why a member could stake everything and simply start over.
    """

    async def test_resetme_clears_the_caller_account(self, db, settings, ctx):
        cog = make_economy(FakeBot(db, settings))
        await db.add_wallet(ALICE, 5_000)
        await db.add_crypto(ALICE, 3)

        await cog.resetme.callback(cog, ctx)

        account = await db.get_account(ALICE)
        assert (account.wallet, account.crypto, account.miner) == (0, 0, 0)
        assert "reset" in ctx.last.lower()

    async def test_the_first_reset_seeds_the_full_starting_bank(self, db, settings, ctx):
        cog = make_economy(FakeBot(db, settings))
        await db.add_wallet(ALICE, 5_000)

        await cog.resetme.callback(cog, ctx)

        assert (await db.get_account(ALICE)).bank == economy.STARTING_BANK

    async def test_resetme_leaves_other_members_alone(self, db, settings, ctx):
        cog = make_economy(FakeBot(db, settings))
        await db.add_wallet(ALICE, 5_000)
        await db.add_wallet(BOB, 500)

        await cog.resetme.callback(cog, ctx)

        assert (await db.get_account(BOB)).wallet == 500

    async def test_resetting_with_no_account_says_so(self, db, settings, ctx):
        cog = make_economy(FakeBot(db, settings))

        await cog.resetme.callback(cog, ctx)

        assert "don't have an account" in ctx.last.lower()
        assert (await db.reset_account(ALICE, now=0.0)).resets == 1

    async def test_a_second_reset_is_allowed_and_seeds_half(self, db, settings, ctx):
        cog = make_economy(FakeBot(db, settings))
        await db.ensure_account(ALICE)
        await cog.resetme.callback(cog, ctx)

        await cog.resetme.callback(cog, ctx)

        assert (await db.get_account(ALICE)).bank == economy.STARTING_BANK // 2

    async def test_spamming_resets_ends_with_nothing(self, db, settings, ctx):
        cog = make_economy(FakeBot(db, settings))
        await db.ensure_account(ALICE)

        for _ in range(economy.RESET_SEED_HALVINGS + 2):
            await cog.resetme.callback(cog, ctx)

        assert (await db.get_account(ALICE)).bank == 0
        assert "nothing" in ctx.last

    async def test_the_reply_warns_what_resetting_again_would_be_worth(self, db, settings, ctx):
        cog = make_economy(FakeBot(db, settings))
        await db.ensure_account(ALICE)

        await cog.resetme.callback(cog, ctx)

        assert f"${economy.reset_seed(1):,}" in ctx.last

    async def test_the_reply_names_the_way_back_to_a_full_stake(self, db, settings, ctx):
        # The schedule is only fair if the escape from it is on screen.
        cog = make_economy(FakeBot(db, settings))
        await db.ensure_account(ALICE)

        await cog.resetme.callback(cog, ctx)

        assert "24 hours" in ctx.last
        assert f"${economy.STARTING_BANK:,}" in ctx.last


class TestIncome:
    async def test_beg_either_pays_or_says_nothing(self, db, settings, ctx):
        cog = _seeded(make_economy(FakeBot(db, settings)), 7)

        for _ in range(20):
            await cog.beg.callback(cog, ctx)

        assert (await db.get_account(ALICE)).wallet >= 0
        assert any("nothing" in message for message in ctx.sent)
        assert any("$" in message for message in ctx.sent)

    async def test_beg_never_pays_more_than_the_cap(self, db, settings, ctx):
        cog = _seeded(make_economy(FakeBot(db, settings)), 3)

        for _ in range(30):
            await cog.beg.callback(cog, ctx)

        assert (await db.get_account(ALICE)).wallet <= 30 * economy.BEG_MAX


class TestDailyInterest:
    """The daily payout, which is a scheduled job rather than a command.

    The schedule itself is discord.py's; what these cover is the part that is
    ours -- that the amount is unchanged from the claim it replaced, that it
    reaches every account rather than only the ones that showed up, and that it
    cannot pay a day twice.
    """

    async def test_it_pays_ten_percent_of_the_bank(self, db, settings):
        await db.add_bank(ALICE, 9_000)

        paid = await db.pay_daily_interest("2026-01-02", settings.max_daily_payout)

        assert (await db.get_account(ALICE)).bank == 11_000
        assert paid is not None
        assert paid.total == 1_000
        assert paid.accounts == 1

    async def test_it_pays_every_account_not_just_the_active_one(self, db, settings):
        # The whole point of the change: nobody claims, so nobody is missed.
        await db.add_bank(ALICE, 9_000)
        await db.add_bank(BOB, 4_000)

        paid = await db.pay_daily_interest("2026-01-02", settings.max_daily_payout)

        assert (await db.get_account(ALICE)).bank == 11_000
        assert (await db.get_account(BOB)).bank == 5_500
        assert paid is not None
        assert paid.accounts == 2
        assert paid.total == 1_500

    async def test_the_cap_binds_per_account(self, db, settings):
        await db.add_bank(ALICE, 10_000_000)

        paid = await db.pay_daily_interest("2026-01-02", settings.max_daily_payout)

        assert paid is not None
        assert paid.total == settings.max_daily_payout

    async def test_an_empty_bank_is_paid_nothing_and_is_not_counted(self, db, settings):
        await db.transfer(ALICE, source="bank", destination="wallet", amount=1_000)

        paid = await db.pay_daily_interest("2026-01-02", settings.max_daily_payout)

        assert (await db.get_account(ALICE)).bank == 0
        assert paid is not None
        assert paid.accounts == 0
        assert paid.total == 0

    async def test_a_second_run_for_the_same_day_pays_nothing(self, db, settings):
        # This is the restart case: the tick fires, the bot restarts a second
        # later, and the startup catch-up runs against a day already paid.
        await db.add_bank(ALICE, 9_000)

        first = await db.pay_daily_interest("2026-01-02", settings.max_daily_payout)
        second = await db.pay_daily_interest("2026-01-02", settings.max_daily_payout)

        assert first is not None
        assert second is None
        assert (await db.get_account(ALICE)).bank == 11_000

    async def test_the_next_day_pays_again(self, db, settings):
        await db.add_bank(ALICE, 9_000)

        await db.pay_daily_interest("2026-01-02", settings.max_daily_payout)
        await db.pay_daily_interest("2026-01-03", settings.max_daily_payout)

        assert (await db.get_account(ALICE)).bank == 12_100

    async def test_the_cog_pays_todays_interest_once(self, db, settings):
        cog = make_economy(FakeBot(db, settings))
        await db.add_bank(ALICE, 9_000)

        await cog.pay_daily_interest()
        await cog.pay_daily_interest()

        assert (await db.get_account(ALICE)).bank == 11_000


class TestDailyInterestIsAnnounced:
    """Nobody claims the payout, so the notice is the only sign it happened.

    It shares the lottery's announcement channel, and deliberately shares its
    contract too: the money has already moved by the time the post is
    attempted, so an unreachable channel is logged and skipped rather than
    raised.
    """

    @staticmethod
    def _announcing(db: Database, channel: FakeChannel) -> Economy:
        settings = Settings(discord_token="placeholder", lottery_announce_channel_id=CHANNEL_ID)
        return make_economy(FakeBot(db, settings, channels={CHANNEL_ID: channel}))

    async def test_a_payout_is_announced_when_a_channel_is_configured(self, db):
        channel = FakeChannel()
        cog = self._announcing(db, channel)
        await db.add_bank(ALICE, 9_000)

        await cog.pay_daily_interest()

        assert len(channel.embeds) == 1
        assert "$1,000" in channel.embeds[0].description
        assert "1 account" in channel.embeds[0].description

    async def test_the_account_count_reads_as_a_plural(self, db):
        channel = FakeChannel()
        cog = self._announcing(db, channel)
        await db.add_bank(ALICE, 9_000)
        await db.add_bank(BOB, 4_000)

        await cog.pay_daily_interest()

        assert "2 accounts" in channel.embeds[0].description

    async def test_a_run_that_paid_nothing_is_not_announced(self, db):
        # A quiet server would otherwise get "$0 across 0 accounts" every
        # morning until someone banked money.
        channel = FakeChannel()
        cog = self._announcing(db, channel)

        await cog.pay_daily_interest()

        assert channel.embeds == []

    async def test_a_repeat_run_for_the_same_day_announces_once(self, db):
        channel = FakeChannel()
        cog = self._announcing(db, channel)
        await db.add_bank(ALICE, 9_000)

        await cog.pay_daily_interest()
        await cog.pay_daily_interest()

        assert len(channel.embeds) == 1

    async def test_no_announcement_without_a_configured_channel(self, db, settings):
        assert settings.lottery_announce_channel_id is None
        cog = make_economy(FakeBot(db, settings))
        await db.add_bank(ALICE, 9_000)

        # With no channel configured the cog must not even attempt a lookup.
        await cog.pay_daily_interest()

        assert (await db.get_account(ALICE)).bank == 11_000

    async def test_an_unreachable_channel_does_not_lose_the_payout(self, db):
        # The money moved before the post was attempted, so a channel that is
        # gone must not turn a paid day into a failed one -- and the day stays
        # paid, so the next run does not credit everyone twice.
        settings = Settings(discord_token="placeholder", lottery_announce_channel_id=CHANNEL_ID)
        cog = make_economy(FakeBot(db, settings))
        await db.add_bank(ALICE, 9_000)

        await cog.pay_daily_interest()

        assert (await db.get_account(ALICE)).bank == 11_000


class TestRob:
    async def test_robbing_yourself_is_refused_and_takes_nothing(self, db, settings, ctx):
        cog = make_economy(FakeBot(db, settings))
        await db.add_wallet(ALICE, 500)

        await cog.rob.callback(cog, ctx, FakeUser(id=ALICE))

        assert "cannot rob yourself" in ctx.last.lower()
        assert (await db.get_account(ALICE)).wallet == 500
        assert ctx.command.cooldown_reset is True

    async def test_robbing_an_empty_wallet_is_refused(self, db, settings, ctx):
        cog = make_economy(FakeBot(db, settings))

        await cog.rob.callback(cog, ctx, FakeUser(id=BOB))

        assert "no money" in ctx.last.lower()
        assert ctx.command.cooldown_reset is True

    async def test_a_successful_robbery_moves_money_between_wallets(self, db, settings, ctx):
        cog = _seeded(make_economy(FakeBot(db, settings)), 1)
        await db.add_wallet(BOB, 1_000)

        for _ in range(20):
            await cog.rob.callback(cog, ctx, FakeUser(id=BOB))

        alice = await db.get_account(ALICE)
        bob = await db.get_account(BOB)
        assert alice.wallet + bob.wallet == 1_000
        assert alice.wallet > 0

    async def test_a_successful_robbery_announces_the_bounty_it_collected(self, db, settings, ctx):
        cog = _seeded(make_economy(FakeBot(db, settings)), 1)
        await db.add_bank(CAROL, 1_000)
        await db.post_bounty(CAROL, BOB, 1_000)
        await db.add_wallet(BOB, 1_000)

        while await db.top_bounties():
            await cog.rob.callback(cog, ctx, FakeUser(id=BOB))

        assert "collected the $900 bounty" in ctx.last


class TestBounty:
    async def test_a_bounty_is_posted_from_the_bank(self, db, settings, ctx):
        cog = make_economy(FakeBot(db, settings))
        await db.add_bank(ALICE, 1_000)
        before = (await db.get_account(ALICE)).bank

        await cog.bounty.callback(cog, ctx, FakeUser(id=BOB), 1_000)

        assert (await db.get_account(ALICE)).bank == before - 1_000
        assert "$900" in ctx.last

    async def test_a_bounty_on_yourself_is_refused(self, db, settings, ctx):
        cog = make_economy(FakeBot(db, settings))
        await db.add_bank(ALICE, 1_000)

        await cog.bounty.callback(cog, ctx, FakeUser(id=ALICE), 1_000)

        assert "yourself" in ctx.last
        assert await db.top_bounties() == []

    async def test_a_bounty_on_a_bot_is_refused(self, db, settings, ctx):
        cog = make_economy(FakeBot(db, settings))
        await db.add_bank(ALICE, 1_000)

        await cog.bounty.callback(cog, ctx, FakeUser(id=BOB, bot=True), 1_000)

        assert await db.top_bounties() == []

    async def test_the_board_lists_open_bounties(self, db, settings, ctx):
        cog = make_economy(FakeBot(db, settings))
        await cog.bounties.callback(cog, ctx)
        assert "Nobody has a bounty" in ctx.embeds[-1].description

        await db.add_bank(ALICE, 1_000)
        await db.post_bounty(ALICE, BOB, 1_000)
        await cog.bounties.callback(cog, ctx)
        assert f"<@{BOB}>" in ctx.embeds[-1].description


async def _buy_security(db, settings, user_id: int, levels: int) -> None:
    """Buy ``levels`` of wallet security for a member, funding the bank first."""
    cog = make_economy(FakeBot(db, settings))
    ctx = FakeContext(author=FakeUser(id=user_id))
    await db.add_bank(user_id, sum(economy.SECURITY_COST.values()))
    for _ in range(levels):
        await cog.secure.callback(cog, ctx)


class TestWalletSecurity:
    async def test_buying_a_level_charges_the_bank_and_reports_the_new_odds(
        self, db, settings, ctx
    ):
        cog = make_economy(FakeBot(db, settings))
        await db.add_bank(ALICE, 10_000)

        await cog.secure.callback(cog, ctx)

        account = await db.get_account(ALICE)
        assert account.security == 1
        assert account.bank == economy.STARTING_BANK + 10_000 - economy.SECURITY_COST[0]
        assert f"{economy.rob_success_percent(1)}%" in ctx.last

    async def test_an_unaffordable_level_is_refused_and_costs_nothing(self, db, settings, ctx):
        cog = make_economy(FakeBot(db, settings))

        await cog.secure.callback(cog, ctx)

        account = await db.get_account(ALICE)
        assert account.security == 0
        assert account.bank == economy.STARTING_BANK
        assert "only have" in ctx.last

    async def test_a_maxed_wallet_cannot_buy_another_level(self, db, settings, ctx):
        cog = make_economy(FakeBot(db, settings))
        await db.add_bank(ALICE, sum(economy.SECURITY_COST.values()))
        for _ in economy.SECURITY_COST:
            await cog.secure.callback(cog, ctx)
        before = (await db.get_account(ALICE)).bank

        await cog.secure.callback(cog, ctx)

        account = await db.get_account(ALICE)
        assert account.security == economy.MAX_SECURITY_LEVEL
        assert account.bank == before
        assert "maximum" in ctx.last

    async def test_a_roll_that_robs_an_open_wallet_is_stopped_by_a_defended_one(
        self, db, settings, ctx
    ):
        # A roll of 45 lands under level 0's 50% and over the top level's. The
        # target, the roll, and the wallet are identical in both halves, so the
        # only thing deciding the outcome is the security that was bought.
        await db.add_wallet(BOB, 1_000)
        cog = make_economy(FakeBot(db, settings))
        cog.rng = ScriptedRandom(randint=45)

        await cog.rob.callback(cog, ctx, FakeUser(id=BOB))
        assert "robbed" in ctx.last
        assert (await db.get_account(ALICE)).wallet == 45

        await _buy_security(db, settings, BOB, economy.MAX_SECURITY_LEVEL)
        await cog.rob.callback(cog, ctx, FakeUser(id=BOB))

        assert "failed" in ctx.last
        assert (await db.get_account(ALICE)).wallet == 45

    async def test_a_failed_robbery_names_the_defense_that_stopped_it(self, db, settings, ctx):
        await db.add_wallet(BOB, 1_000)
        await _buy_security(db, settings, BOB, 1)
        cog = make_economy(FakeBot(db, settings))
        cog.rng = ScriptedRandom(randint=45)

        await cog.rob.callback(cog, ctx, FakeUser(id=BOB))

        assert "security is at level 1" in ctx.last

    async def test_a_failed_robbery_on_an_open_wallet_mentions_no_defense(self, db, settings, ctx):
        await db.add_wallet(BOB, 1_000)
        cog = make_economy(FakeBot(db, settings))
        cog.rng = ScriptedRandom(randint=99)

        await cog.rob.callback(cog, ctx, FakeUser(id=BOB))

        assert "failed" in ctx.last
        assert "security" not in ctx.last


class TestMining:
    async def test_mining_without_a_miner_is_refused(self, db, settings, ctx):
        cog = Mining(FakeBot(db, settings))

        await cog.mine.callback(cog, ctx)

        assert "need to buy" in ctx.last.lower()
        assert ctx.command.cooldown_reset is True

    async def test_the_admin_miner_yields_the_full_amount(self, db, settings, ctx):
        cog = Mining(FakeBot(db, settings))
        await db.set_miner_level(ALICE, economy.ADMIN_MINER_LEVEL)

        await cog.mine.callback(cog, ctx)

        assert (await db.get_account(ALICE)).crypto == economy.ADMIN_MINE_YIELD

    async def test_a_listed_user_always_mines(self, db, settings, ctx):
        configured = Settings(discord_token="placeholder", always_mine_user_ids=frozenset({ALICE}))
        cog = Mining(FakeBot(db, configured))
        await db.set_miner_level(ALICE, 1)

        for _ in range(5):
            await cog.mine.callback(cog, ctx)

        assert (await db.get_account(ALICE)).crypto == 5

    async def test_a_level_one_miner_sometimes_finds_nothing(self, db, settings, ctx):
        cog = _seeded(Mining(FakeBot(db, settings)), 42)
        await db.set_miner_level(ALICE, 1)

        for _ in range(50):
            await cog.mine.callback(cog, ctx)

        assert any("nothing" in message for message in ctx.sent)


class TestUpgrade:
    async def test_the_first_upgrade_is_affordable_from_the_starting_bank(self, db, settings, ctx):
        cog = Mining(FakeBot(db, settings))

        await cog.upgrade.callback(cog, ctx)

        account = await db.get_account(ALICE)
        assert account.miner == 1
        assert account.bank == economy.STARTING_BANK - 100
        assert "1%" in ctx.last

    async def test_an_unaffordable_upgrade_names_the_price(self, db, settings, ctx):
        cog = Mining(FakeBot(db, settings))
        await db.set_miner_level(ALICE, 1)

        await cog.upgrade.callback(cog, ctx)

        assert "$5,000" in ctx.last
        assert (await db.get_account(ALICE)).miner == 1

    async def test_a_maxed_miner_cannot_upgrade(self, db, settings, ctx):
        cog = Mining(FakeBot(db, settings))
        await db.set_miner_level(ALICE, economy.MAX_MINER_LEVEL)
        await db.add_bank(ALICE, 10_000_000)

        await cog.upgrade.callback(cog, ctx)

        assert "maximum" in ctx.last.lower()
        assert (await db.get_account(ALICE)).miner == economy.MAX_MINER_LEVEL


class TestFlyxcoinMarket:
    async def test_buying_defaults_to_what_you_can_afford(self, db, settings, ctx):
        cog = Mining(FakeBot(db, settings))
        await db.add_bank(ALICE, 24_000)

        await cog.flx_buy.callback(cog, ctx, None)

        assert (await db.get_account(ALICE)).crypto == 2

    async def test_buying_with_too_little_money_explains_the_price(self, db, settings, ctx):
        cog = Mining(FakeBot(db, settings))

        await cog.flx_buy.callback(cog, ctx, None)

        assert "$10,000" in ctx.last
        assert (await db.get_account(ALICE)).crypto == 0

    async def test_selling_defaults_to_everything(self, db, settings, ctx):
        cog = Mining(FakeBot(db, settings))
        await db.add_crypto(ALICE, 3)

        await cog.flx_sell.callback(cog, ctx, None)

        account = await db.get_account(ALICE)
        assert account.crypto == 0
        assert account.bank == economy.STARTING_BANK + 30_000

    async def test_pnl_shows_cost_and_profit(self, db, settings, ctx):
        cog = Mining(FakeBot(db, settings))
        await db.add_bank(ALICE, 20_000)
        await db.buy_crypto(ALICE, 2, "2027-01-01", 100)
        await db.set_market(economy.MarketState(price=9_000))
        await db.sell_crypto(ALICE, 1)

        await cog.flx_pnl.callback(cog, ctx)

        shown = [field.value for field in ctx.embeds[-1].fields]
        assert shown == [
            "1, bought at $10,000 each on average",
            "$10,000",
            "$9,000",
            "-$1,000",
            "-$1,000",
        ]

    async def test_selling_nothing_says_so(self, db, settings, ctx):
        cog = Mining(FakeBot(db, settings))

        await cog.flx_sell.callback(cog, ctx, None)

        assert "do not have" in ctx.last.lower()

    async def test_sending_to_yourself_is_refused(self, db, settings, ctx):
        cog = Mining(FakeBot(db, settings))
        await db.add_crypto(ALICE, 5)

        await cog.flx_send.callback(cog, ctx, FakeUser(id=ALICE), 1)

        assert "yourself" in ctx.last.lower()
        assert (await db.get_account(ALICE)).crypto == 5

    async def test_sending_moves_coins(self, db, settings, ctx):
        cog = Mining(FakeBot(db, settings))
        await db.add_crypto(ALICE, 5)

        await cog.flx_send.callback(cog, ctx, FakeUser(id=BOB), 2)

        assert (await db.get_account(ALICE)).crypto == 3
        assert (await db.get_account(BOB)).crypto == 2


class TestCasino:
    async def test_an_invalid_coinflip_guess_costs_nothing(self, db, settings, ctx):
        cog = Gambling(FakeBot(db, settings))
        await db.add_wallet(ALICE, 100)

        await cog.coinflip.callback(cog, ctx, "edge", 50)

        assert (await db.get_account(ALICE)).wallet == 100
        assert "invalid" in ctx.last.lower()

    async def test_a_coinflip_bet_beyond_the_wallet_is_refused(self, db, settings, ctx):
        cog = Gambling(FakeBot(db, settings))
        await db.add_wallet(ALICE, 10)

        with pytest.raises(InsufficientFundsError):
            await cog.coinflip.callback(cog, ctx, "heads", 11)

        assert (await db.get_account(ALICE)).wallet == 10

    async def test_a_coinflip_settles_to_one_of_two_outcomes(self, db, settings, ctx):
        cog = _seeded(Gambling(FakeBot(db, settings)), 5)
        await db.add_wallet(ALICE, 100)

        await cog.coinflip.callback(cog, ctx, "heads", 100)

        assert (await db.get_account(ALICE)).wallet in {0, 200}

    async def test_an_rps_tie_goes_to_the_house(self, db, settings, ctx):
        # Refunding the tie is what made RPS pay +33%. The house takes it now,
        # which leaves the game at exactly 0%.
        cog = Gambling(FakeBot(db, settings))
        cog.rng = ScriptedRandom(choice="rock")
        await db.add_wallet(ALICE, 100)

        await cog.rps.callback(cog, ctx, "rock", 100)

        assert (await db.get_account(ALICE)).wallet == 0
        assert "tie" in ctx.last.lower()

    async def test_an_rps_win_returns_three_times_the_stake(self, db, settings, ctx):
        cog = Gambling(FakeBot(db, settings))
        cog.rng = ScriptedRandom(choice="scissors")
        await db.add_wallet(ALICE, 100)

        await cog.rps.callback(cog, ctx, "rock", 100)

        assert (await db.get_account(ALICE)).wallet == 300
        # The message quotes what lands in the wallet, as every other game does.
        assert "$300" in ctx.last

    async def test_an_rps_loss_keeps_the_stake(self, db, settings, ctx):
        cog = Gambling(FakeBot(db, settings))
        cog.rng = ScriptedRandom(choice="paper")
        await db.add_wallet(ALICE, 100)

        await cog.rps.callback(cog, ctx, "rock", 100)

        assert (await db.get_account(ALICE)).wallet == 0

    async def test_an_invalid_rps_move_costs_nothing(self, db, settings, ctx):
        cog = Gambling(FakeBot(db, settings))
        await db.add_wallet(ALICE, 100)

        await cog.rps.callback(cog, ctx, "dynamite", 50)

        assert (await db.get_account(ALICE)).wallet == 100

    async def test_a_dice_win_returns_six_times_the_stake(self, db, settings, ctx):
        cog = Gambling(FakeBot(db, settings))
        cog.rng = ScriptedRandom(randint=4)
        await db.add_wallet(ALICE, 100)

        await cog.dice.callback(cog, ctx, 4, 100)

        assert (await db.get_account(ALICE)).wallet == 600

    async def test_a_dice_loss_keeps_the_stake(self, db, settings, ctx):
        cog = Gambling(FakeBot(db, settings))
        cog.rng = ScriptedRandom(randint=4)
        await db.add_wallet(ALICE, 100)

        await cog.dice.callback(cog, ctx, 5, 100)

        assert (await db.get_account(ALICE)).wallet == 0

    async def test_an_invalid_roulette_bet_costs_nothing(self, db, settings, ctx):
        cog = Gambling(FakeBot(db, settings))
        await db.add_wallet(ALICE, 100)

        await cog.roulette.callback(cog, ctx, "37", 50)

        assert (await db.get_account(ALICE)).wallet == 100
        assert "not a valid bet" in ctx.last.lower()

    async def test_a_straight_roulette_win_returns_35_times_the_stake(self, db, settings, ctx):
        cog = Gambling(FakeBot(db, settings))
        cog.rng = ScriptedRandom(choice=17)
        await db.add_wallet(ALICE, 100)

        await cog.roulette.callback(cog, ctx, "17", 100)

        assert (await db.get_account(ALICE)).wallet == 3_500

    async def test_a_roulette_color_win_returns_twice_the_stake(self, db, settings, ctx):
        cog = Gambling(FakeBot(db, settings))
        cog.rng = ScriptedRandom(choice=1)
        await db.add_wallet(ALICE, 100)

        await cog.roulette.callback(cog, ctx, "red", 100)

        assert (await db.get_account(ALICE)).wallet == 200

    async def test_a_color_bet_loses_on_a_green_pocket(self, db, settings, ctx):
        cog = Gambling(FakeBot(db, settings))
        cog.rng = ScriptedRandom(choice="00")
        await db.add_wallet(ALICE, 100)

        await cog.roulette.callback(cog, ctx, "red", 100)

        assert (await db.get_account(ALICE)).wallet == 0
        assert "lost" in ctx.text.lower()

    async def test_betting_on_zero_does_not_win_on_double_zero(self, db, settings, ctx):
        # Version 1 collapsed 00 into 0, so a bet on 0 won on both pockets.
        cog = Gambling(FakeBot(db, settings))
        cog.rng = ScriptedRandom(choice="00")
        await db.add_wallet(ALICE, 100)

        await cog.roulette.callback(cog, ctx, "0", 100)

        assert (await db.get_account(ALICE)).wallet == 0


class TestLeaderboards:
    async def test_the_leaderboard_lists_members(self, db, settings, ctx):
        cog = make_economy(FakeBot(db, settings))
        await db.add_wallet(ALICE, 5_000)
        await db.add_wallet(BOB, 100)

        await cog.leaderboard.callback(cog, ctx)

        description = ctx.embeds[0].description
        assert f"<@{ALICE}>" in description
        assert f"<@{BOB}>" in description

    async def test_the_wallet_board_ignores_banked_cash(self, db, settings, ctx):
        cog = make_economy(FakeBot(db, settings))
        await db.add_bank(ALICE, 1_000_000)
        await db.add_wallet(BOB, 5)

        await cog.wallets.callback(cog, ctx)

        description = ctx.embeds[0].description
        assert f"<@{BOB}>" in description
        assert f"<@{ALICE}>" not in description

    async def test_balance_reports_every_holding(self, db, settings, ctx):
        cog = make_economy(FakeBot(db, settings))
        await db.add_wallet(ALICE, 250)
        await db.add_crypto(ALICE, 2)

        await cog.balance.callback(cog, ctx, None)

        values = [field.value for field in ctx.embeds[0].fields]
        assert "$250" in values
        assert "2" in values

    async def test_balance_shows_the_wallet_security_level(self, db, settings, ctx):
        cog = make_economy(FakeBot(db, settings))
        await _buy_security(db, settings, ALICE, 2)

        await cog.balance.callback(cog, ctx, None)

        fields = {field.name: field.value for field in ctx.embeds[0].fields}
        assert fields["Wallet Security:"] == "Level 2"

    async def test_security_shares_a_row_with_the_miner_level(self, db, settings, ctx):
        cog = make_economy(FakeBot(db, settings))

        await cog.balance.callback(cog, ctx, None)

        # Discord lays consecutive inline fields out as columns of one row, the
        # way Wallet and Bank are paired, and a non-inline field ends the row.
        fields = ctx.embeds[0].fields
        names = [field.name for field in fields]
        miner = names.index("Miner Level:")
        assert names[miner + 1] == "Wallet Security:"
        assert fields[miner].inline is True
        assert fields[miner + 1].inline is True
        assert fields[miner - 1].inline is False


class TestSlots:
    async def test_a_losing_spin_keeps_the_stake(self, db, settings, ctx):
        cog = Gambling(FakeBot(db, settings))
        cherries = next(s for s in economy.SLOT_REEL if s.name == "cherries")
        lemons = next(s for s in economy.SLOT_REEL if s.name == "lemons")
        grapes = next(s for s in economy.SLOT_REEL if s.name == "grapes")
        cog.rng = CyclingRandom(choices=[cherries, lemons, grapes])
        await db.add_wallet(ALICE, 100)

        await cog.slots.callback(cog, ctx, 100)

        assert (await db.get_account(ALICE)).wallet == 0
        assert "no match" in ctx.text.lower()

    async def test_a_jackpot_pays_the_symbol_rate(self, db, settings, ctx):
        cog = Gambling(FakeBot(db, settings))
        gems = next(s for s in economy.SLOT_REEL if s.name == "gems")
        cog.rng = ScriptedRandom(choice=gems)
        await db.add_wallet(ALICE, 100)

        await cog.slots.callback(cog, ctx, 100)

        assert (await db.get_account(ALICE)).wallet == 100 * gems.triple_return
        assert "three gems" in ctx.text.lower()

    async def test_a_paying_pair_returns_twice_the_stake(self, db, settings, ctx):
        cog = Gambling(FakeBot(db, settings))
        stars = next(s for s in economy.SLOT_REEL if s.name == "stars")
        cherries = next(s for s in economy.SLOT_REEL if s.name == "cherries")
        cog.rng = CyclingRandom(choices=[stars, stars, cherries])
        await db.add_wallet(ALICE, 100)

        await cog.slots.callback(cog, ctx, 100)

        assert (await db.get_account(ALICE)).wallet == 100 * economy.SLOT_PAIR_RETURN
        assert "a pair of stars" in ctx.text.lower()

    async def test_the_reels_are_shown(self, db, settings, ctx):
        cog = _seeded(Gambling(FakeBot(db, settings)), 4)
        await db.add_wallet(ALICE, 100)

        await cog.slots.callback(cog, ctx, 100)

        assert any(symbol.emoji in ctx.text for symbol in economy.SLOT_REEL)

    async def test_a_bet_beyond_the_wallet_is_refused(self, db, settings, ctx):
        cog = Gambling(FakeBot(db, settings))
        await db.add_wallet(ALICE, 10)

        with pytest.raises(InsufficientFundsError):
            await cog.slots.callback(cog, ctx, 11)

        assert (await db.get_account(ALICE)).wallet == 10
        # A refused bet costs nothing, and that includes the cooldown.
        assert cog.slots_wait(ALICE) == 0

    async def test_a_spin_that_lands_keeps_the_cooldown(self, db, settings, ctx):
        cog = _seeded(Gambling(FakeBot(db, settings)), 4)
        await db.add_wallet(ALICE, 200)

        await cog.slots.callback(cog, ctx, 100)

        assert cog.slots_wait(ALICE) > economy.SLOTS_COOLDOWN_SECONDS - 5
        with pytest.raises(commands.CommandOnCooldown):
            await cog.slots.callback(cog, ctx, 100)
        assert (await db.get_account(ALICE)).wallet >= 0

    async def test_the_wallet_never_goes_negative_over_many_spins(self, db, settings, ctx):
        cog = _seeded(Gambling(FakeBot(db, settings)), 11)
        await db.add_wallet(ALICE, 1_000)

        for _ in range(100):
            balance = (await db.get_account(ALICE)).wallet
            if balance < 10:
                break
            cog._slots_ready.clear()
            await cog.slots.callback(cog, ctx, 10)
            assert (await db.get_account(ALICE)).wallet >= 0


class TestWar:
    async def test_a_higher_card_wins_double(self, db, settings, ctx):
        cog = Gambling(FakeBot(db, settings))
        cog.rng = ScriptedRandom(sample=[economy.Card(14, "♠"), economy.Card(5, "♥")])
        await db.add_wallet(ALICE, 100)

        await cog.war.callback(cog, ctx, 100)

        assert (await db.get_account(ALICE)).wallet == 200
        assert "you win" in ctx.text.lower()

    async def test_a_lower_card_loses_the_stake(self, db, settings, ctx):
        cog = Gambling(FakeBot(db, settings))
        cog.rng = ScriptedRandom(sample=[economy.Card(3, "♠"), economy.Card(12, "♥")])
        await db.add_wallet(ALICE, 100)

        await cog.war.callback(cog, ctx, 100)

        assert (await db.get_account(ALICE)).wallet == 0
        assert "you lose" in ctx.text.lower()

    async def test_a_tie_returns_the_stake(self, db, settings, ctx):
        cog = Gambling(FakeBot(db, settings))
        cog.rng = ScriptedRandom(sample=[economy.Card(9, "♠"), economy.Card(9, "♦")])
        await db.add_wallet(ALICE, 100)

        await cog.war.callback(cog, ctx, 100)

        assert (await db.get_account(ALICE)).wallet == 100
        assert "tie" in ctx.text.lower()

    async def test_both_cards_are_shown(self, db, settings, ctx):
        cog = Gambling(FakeBot(db, settings))
        cog.rng = ScriptedRandom(sample=[economy.Card(14, "♠"), economy.Card(2, "♥")])
        await db.add_wallet(ALICE, 100)

        await cog.war.callback(cog, ctx, 100)

        assert "A♠" in ctx.text
        assert "2♥" in ctx.text

    async def test_a_bet_beyond_the_wallet_is_refused(self, db, settings, ctx):
        cog = Gambling(FakeBot(db, settings))
        await db.add_wallet(ALICE, 10)

        with pytest.raises(InsufficientFundsError):
            await cog.war.callback(cog, ctx, 11)

        assert (await db.get_account(ALICE)).wallet == 10


#: A creator to DM. Any id works; it only has to match FakeBot's user map.
CREATOR_ID = 424_242_424_242_424_242


def _with_creator(settings: Settings) -> Settings:
    return settings.model_copy(update={"creator_tax_user_id": CREATOR_ID})


class TestMarketTick:
    """The scheduled tick, driven directly rather than through its timer."""

    async def _tick_until_run_starts(self, cog: Market, limit: int = 20_000) -> bool:
        """Tick until one starts a run, leaving only that tick's effects behind.

        The recorded presence is cleared before every tick, so afterwards it
        reflects the run-starting tick alone. Without that a value left by an
        earlier calm tick would make a tick that died look like one that
        finished.
        """
        for _ in range(limit):
            before = await cog.db.get_market()
            cog.bot.presence = None
            await cog.tick_loop.coro(cog)
            if before.regime == "calm" and (await cog.db.get_market()).regime != "calm":
                return True
        return False

    async def test_a_tick_moves_and_stores_the_price(self, db, settings):
        cog = make_market(FakeBot(db, settings))
        cog.rng = random.Random(1)

        await cog.tick_loop.coro(cog)

        assert (await db.get_market()).price != 0

    async def test_a_tick_records_the_price_for_the_dashboard(self, db, settings):
        cog = make_market(FakeBot(db, settings))
        cog.rng = random.Random(1)

        await cog.tick_loop.coro(cog)

        assert [price for _, price in await db.price_history(0)] == [(await db.get_market()).price]

    async def test_a_run_is_carried_across_ticks(self, db, settings):
        # The whole reason the regime is persisted: a run has to survive the
        # tick that started it, and a restart in the middle of one.
        cog = make_market(FakeBot(db, settings))
        cog.rng = random.Random(3)

        assert await self._tick_until_run_starts(cog), "no run started"
        started = await db.get_market()
        await cog.tick_loop.coro(cog)
        after = await db.get_market()

        assert started.ticks_left > 0
        assert after.regime == started.regime
        assert after.ticks_left == started.ticks_left - 1

    async def test_the_creator_is_dmed_when_a_run_starts(self, db, settings):
        creator = FakeRecipient()
        cog = make_market(FakeBot(db, _with_creator(settings), users={CREATOR_ID: creator}))
        cog.rng = random.Random(3)

        assert await self._tick_until_run_starts(cog), "no run started"

        assert len(creator.embeds) == 1

    async def test_quiet_ticks_do_not_dm_the_creator(self, db, settings):
        creator = FakeRecipient()
        cog = make_market(FakeBot(db, _with_creator(settings), users={CREATOR_ID: creator}))
        cog.rng = random.Random(7)

        # Seeded so the first handful of ticks are calm; a DM here would mean
        # the creator is pinged every five minutes forever.
        for _ in range(5):
            await cog.tick_loop.coro(cog)
            if (await db.get_market()).regime != "calm":
                pytest.skip("this seed started a run immediately")

        assert creator.embeds == []

    async def test_a_continuing_run_does_not_dm_again(self, db, settings):
        creator = FakeRecipient()
        cog = make_market(FakeBot(db, _with_creator(settings), users={CREATOR_ID: creator}))
        cog.rng = random.Random(3)

        assert await self._tick_until_run_starts(cog), "no run started"
        while (await db.get_market()).regime != "calm":
            await cog.tick_loop.coro(cog)

        assert len(creator.embeds) == 1

    async def test_no_creator_configured_means_no_dm_and_no_error(self, db, settings):
        cog = make_market(FakeBot(db, settings))
        cog.rng = random.Random(3)

        assert await self._tick_until_run_starts(cog), "no run started"

        assert (await db.get_market()).regime != "calm"

    async def test_a_creator_who_blocks_dms_does_not_break_the_tick(self, db, settings):
        # The contract every background job here keeps: the real work has
        # already happened, so an unreachable recipient is logged, not raised.
        creator = FakeRecipient(fails=True)
        cog = make_market(FakeBot(db, _with_creator(settings), users={CREATOR_ID: creator}))
        cog.rng = random.Random(3)

        assert await self._tick_until_run_starts(cog), "no run started"

        # The status update comes after the DM attempt, so its presence here is
        # what proves the Forbidden was contained rather than ending the tick.
        assert cog.bot.presence is not None
        assert (await db.get_market()).regime != "calm"

    async def test_an_unreachable_creator_does_not_break_the_tick(self, db, settings):
        # Not in the user cache and not fetchable, which is what an id for
        # somebody who left every shared server looks like.
        cog = make_market(FakeBot(db, _with_creator(settings)))
        cog.rng = random.Random(3)

        assert await self._tick_until_run_starts(cog), "no run started"

        assert cog.bot.presence is not None
        assert (await db.get_market()).regime != "calm"

    async def test_an_armed_run_plays_out_on_the_next_tick(self, db, settings):
        # The owner-only trigger writes the regime and stops; the scheduled tick
        # is what actually moves the price, so a triggered run and a
        # spontaneous one take the same path.
        cog = make_market(FakeBot(db, settings))
        cog.rng = random.Random(1)
        await db.set_market(
            economy.MarketState(price=economy.FLX_PRICE, regime="bull", ticks_left=20)
        )

        start = economy.FLX_PRICE
        for _ in range(20):
            await cog.tick_loop.coro(cog)
        state = await db.get_market()

        assert state.price > start * 1.15
        assert state.regime == "calm"

    async def test_an_armed_run_does_not_dm_the_creator(self, db, settings):
        # The creator triggered it, so telling them about it is noise. It falls
        # out of the design rather than being special-cased: by the time the
        # tick runs, the market is already in the regime the notice watches for.
        creator = FakeRecipient()
        cog = make_market(FakeBot(db, _with_creator(settings), users={CREATOR_ID: creator}))
        cog.rng = random.Random(1)
        await db.set_market(
            economy.MarketState(price=economy.FLX_PRICE, regime="bear", ticks_left=5)
        )

        for _ in range(5):
            await cog.tick_loop.coro(cog)

        assert creator.embeds == []

    async def test_a_tick_updates_the_status(self, db, settings):
        cog = make_market(FakeBot(db, settings))
        cog.rng = random.Random(1)

        await cog.tick_loop.coro(cog)

        assert "FLX" in cog.bot.presence.name
