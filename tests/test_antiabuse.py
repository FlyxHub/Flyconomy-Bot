"""Tests for the exploit defences.

Each class here corresponds to a hole that was found by measuring the economy,
so these are regression tests: if one fails, that exploit is open again.
"""

from __future__ import annotations

import datetime
import itertools
import random
import time
from collections.abc import AsyncIterator
from fractions import Fraction
from pathlib import Path

import pytest

from flyconomy import (
    crash,
    derby,
    economy,
    embeds,
    heist,
    jackpot,
    mines,
    tictactoe,
    tournament,
)
from flyconomy.bot import describe_command_error
from flyconomy.cogs.base import BaseCog
from flyconomy.cogs.gambling import Gambling
from flyconomy.cogs.mining import Mining
from flyconomy.config import Settings
from flyconomy.database import Database
from flyconomy.errors import (
    BetTooLargeError,
    DailyBuyLimitError,
    FlyconomyError,
    RateLimitedError,
)
from flyconomy.ratelimit import SlidingWindowLimiter
from flyconomy.views import BlackjackView
from tests.conftest import ALICE, BOB, CAROL
from tests.test_cog_behavior import FakeBot, FakeContext, FakeUser
from tests.test_matches import alice, bob, build_match
from tests.test_views import live_game

#: Every wagering command, as (name, arguments before the stake).
WAGER_COMMANDS = [
    ("coinflip", ("heads",)),
    ("rps", ("rock",)),
    ("dice", (3,)),
    ("slots", ()),
    ("war", ()),
    ("blackjack_command", ()),
    ("crash_command", ()),
    ("mines_command", ()),
    ("jackpot_command", ()),
    ("tictactoe_command", (FakeUser(id=BOB),)),
]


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


class TestNoGameIsProfitable:
    """The root cause. A game with a positive expected value is a money printer
    that no rate limit can close, because the profit is per play rather than
    per second."""

    def test_coinflip_is_fair(self):
        assert 0.5 * (economy.COINFLIP_RETURN - 1) + 0.5 * -1 == 0

    def test_dice_is_fair(self):
        ev = (1 / 6) * (economy.DICE_RETURN - 1) + (5 / 6) * -1
        assert ev == pytest.approx(0)

    def test_rps_is_fair(self):
        # Version 1 refunded the tie, which paid +33.33%.
        ev = (
            (1 / 3) * (economy.RPS_RETURN - 1)
            + (1 / 3) * (economy.RPS_TIE_RETURN - 1)
            + (1 / 3) * -1
        )
        assert ev == pytest.approx(0)

    def test_an_rps_tie_is_not_refunded(self):
        assert economy.RPS_TIE_RETURN == 0

    def test_war_is_fair(self):
        hands = list(itertools.permutations(economy.DECK, 2))
        assert sum(economy.war_payout_multiplier(p, d) - 1 for p, d in hands) == 0

    def test_slots_favours_the_house(self):
        spins = list(itertools.product(economy.SLOT_REEL, repeat=economy.SLOT_REEL_COUNT))
        rtp = Fraction(sum(economy.slots_payout_multiplier(s) for s in spins), len(spins))
        assert rtp < 1

    @pytest.mark.parametrize("bet", ["red", 7])
    def test_roulette_favours_the_house(self, bet):
        wheel = economy.ROULETTE_WHEEL
        ev = sum(economy.roulette_payout_multiplier(bet, p) - 1 for p in wheel) / len(wheel)
        assert ev < 0

    @pytest.mark.parametrize("target", [1.5, 2.0, 5.0, 10.0])
    def test_crash_favours_the_house_at_every_target(self, target):
        """Unlike blackjack, crash's edge is provably flat across every
        cash-out strategy -- see crash.Game.deal's docstring for the
        derivation. This is a coarse regression check against the actual
        sampler; the detailed magnitude proof lives in tests/test_crash.py."""
        rng = random.Random(99)
        stake = 100
        staked = 0
        returned = 0
        for _ in range(100_000):
            game = crash.Game.deal(stake, rng)
            staked += game.stake
            if game.crash_point >= target:
                returned += crash.payout(game.stake, target)
        edge = (staked - returned) / staked
        assert edge > 0, f"target {target}x gave the player an edge"

    @pytest.mark.parametrize("mine_count", list(range(mines.MIN_MINES, mines.MAX_MINES + 1)))
    def test_mines_favours_the_house_at_every_depth(self, mine_count):
        """Mines is the second game whose edge has to hold across strategies
        rather than at one point, and unlike crash its outcome space is small
        enough to enumerate exactly: every board, every depth, no sampling.

        A player picks how deep to go, so a depth that paid better than fair
        would be a best strategy, and a best strategy is what turns a casino
        game into a faucet. The detailed argument lives in tests/test_mines.py;
        this is the invariant stated where the rest of them are."""
        for depth in range(1, mines.safe_tiles(mine_count) + 1):
            returned = mines.survival_probability(mine_count, depth) * mines.multiplier_for(
                mine_count, depth
            )
            assert returned <= 1, f"{mine_count} mines at depth {depth} returns {returned:.4f}"

    def test_mines_cannot_pay_an_unbounded_multiple_of_the_table_limit(self):
        """The cap is the only thing bounding a cleared board. Uncapped, eight
        mines fully cleared pays 12,484x -- fair, but $1.2B at the table limit,
        which is a fifth of the season's whole supply ceiling from one press."""
        assert mines.MAX_MULTIPLIER <= 100
        for mine_count in range(mines.MIN_MINES, mines.MAX_MINES + 1):
            for depth in range(1, mines.safe_tiles(mine_count) + 1):
                assert mines.multiplier_for(mine_count, depth) <= mines.MAX_MULTIPLIER

    @pytest.mark.parametrize("bet", [1, 100, 10_000, 1_000_000])
    @pytest.mark.parametrize("game", [tictactoe])
    def test_a_head_to_head_match_cannot_pay_out_more_than_was_staked(self, game, bet):
        """A match is zero-sum before the cut however well anybody plays: the
        two stakes are the whole pot, and the winner takes less than it. Skill
        decides which player the money moves to, never how much there is."""
        assert game.payout(bet * 2) <= bet * 2

    @pytest.mark.parametrize(
        "antes", [(100, 100), (100, 900), (1, 1_000_000), (500, 300, 200), (10_000,) * 8]
    )
    def test_the_jackpot_is_negative_for_every_entrant(self, antes):
        """A player-funded pot is the one game where the players are each
        other's opposition, so it cannot print money however the pot is split:
        the payout is always smaller than the antes that made it. Weighting the
        odds by ante keeps every entrant on the same edge as well as below
        zero -- tests/test_jackpot.py makes that argument in full."""
        pot = sum(antes)
        for ante in antes:
            profit = jackpot.win_chance(ante, pot) * jackpot.payout(pot) - ante
            assert profit <= 0, f"an ante of {ante} in a pot of {pot} profits {profit:+.2f}"

    def test_no_game_pays_more_than_it_takes(self):
        """The property that actually matters: nothing has a positive edge."""
        edges = {
            "coinflip": 0.5 * (economy.COINFLIP_RETURN - 1) + 0.5 * -1,
            "dice": (1 / 6) * (economy.DICE_RETURN - 1) + (5 / 6) * -1,
            "rps": (1 / 3) * (economy.RPS_RETURN - 1)
            + (1 / 3) * (economy.RPS_TIE_RETURN - 1)
            + (1 / 3) * -1,
            "jackpot": (jackpot.win_chance(10_000, 20_000) * jackpot.payout(20_000) - 10_000)
            / 10_000,
            # Two evenly matched players each win half the time.
            "tictactoe": (0.5 * tictactoe.payout(20_000) - 10_000) / 10_000,
            # Mines at its default board, stopped halfway. Any other depth or
            # mine count gives the same figure, which is the point of it.
            "mines": mines.survival_probability(mines.DEFAULT_MINES, 6)
            * mines.multiplier_for(mines.DEFAULT_MINES, 6)
            - 1,
            # Both enumerated in full in tests/test_rounds.py.
            "derby": derby.payout(10_000, derby.Runner("x", 32)) * 32 / 1_000_000 - 1,
            "heist": 0.8 * 0.55 * heist.payout(10_000, ["quiet", "loud"]) / 10_000 - 1,
        }
        for name, edge in edges.items():
            assert edge <= 1e-9, f"{name} pays players {edge:+.4f} per unit staked"


class TestFaucetsAreThrottled:
    def test_begging_cannot_outpace_a_maximum_level_miner(self):
        beg_per_hour = (
            (1 / economy.BEG_SUCCESS_ODDS)
            * ((economy.BEG_MIN + economy.BEG_MAX) / 2)
            * (3600 / economy.BEG_COOLDOWN_SECONDS)
        )
        mine_per_hour = economy.FLX_PRICE * (
            economy.MINE_CHANCE_PERCENT[economy.MAX_MINER_LEVEL] / 100
        )
        assert beg_per_hour < mine_per_hour

    def test_every_faucet_has_a_cooldown(self):
        for seconds in (
            economy.BEG_COOLDOWN_SECONDS,
            economy.MINE_COOLDOWN_SECONDS,
        ):
            assert seconds > 0

    def test_the_daily_faucet_is_bounded_by_its_schedule_not_a_cooldown(self):
        # `daily` is no longer claimed, so there is no cooldown to check. What
        # bounds it now is that the payout runs once per calendar day and is
        # capped per account -- and the day is a primary key in the database,
        # so a restart cannot buy a second run. Both halves have to hold.
        assert economy.DAILY_PAYOUT_PERIOD_SECONDS == 60 * 60 * 24
        assert economy.DAILY_PAYOUT_CAP > 0


class TestResettingIsNotAnIncome:
    """`resetme` seeds money out of nothing, so it is a faucet like any other.

    It is the one faucet with no cooldown at all -- a member may run it as
    often as they like -- so the bound has to come from the payout instead. A
    chain of resets is a convergent series, and its whole sum is what a member
    can earn per day no matter how they space the resets inside that day.
    """

    #: The most a chain can ever pay, however long it runs.
    def _chain_total(self) -> int:
        return sum(economy.reset_seed(n) for n in range(1_000))

    def test_a_chain_pays_a_finite_total_however_long_it_runs(self):
        assert self._chain_total() == 1_750

    def test_a_days_worth_of_resetting_cannot_outpace_begging(self):
        # The chain can be run through in seconds, but it cannot be run again
        # until it expires, so a day is the honest unit to compare.
        beg_per_day = (
            (1 / economy.BEG_SUCCESS_ODDS)
            * ((economy.BEG_MIN + economy.BEG_MAX) / 2)
            * (86_400 / economy.BEG_COOLDOWN_SECONDS)
        )
        assert self._chain_total() < beg_per_day

    def test_a_days_worth_of_resetting_is_under_a_single_daily(self):
        assert self._chain_total() < economy.DAILY_PAYOUT_CAP

    def test_a_whole_season_of_resetting_stays_linear(self):
        # One chain per day for a year: linear, and small next to the daily it
        # is measured against. Nothing here compounds, so no cap is needed.
        season_total = 365 * self._chain_total()
        assert season_total < 365 * economy.DAILY_PAYOUT_CAP

    def test_every_reset_after_the_first_pays_less_than_the_one_before(self):
        # The property the bound rests on: without it the series diverges and
        # spamming pays forever.
        seeds = [economy.reset_seed(n) for n in range(economy.RESET_SEED_HALVINGS + 3)]
        assert seeds[-1] == 0
        assert all(later <= earlier for earlier, later in itertools.pairwise(seeds))

    def test_a_chain_cannot_be_refreshed_faster_than_a_day(self):
        # The seed only returns to full after a full cycle of not resetting,
        # measured from the last reset rather than the first.
        last = 5_000.0
        assert economy.chained_resets(3, last, last + economy.RESET_CYCLE_SECONDS - 1) == 3
        assert economy.chained_resets(3, last, last + economy.RESET_CYCLE_SECONDS) == 0


class TestAResetForfeitsWhatIsStillInPlay:
    """A reset replaces the account while one of its games can still be live.

    Staking a wallet into a board, resetting for the seed, and then cashing
    out used to land the winnings in the fresh account, so the reset cost
    nothing. A payout now only reaches the account that staked it.
    """

    async def test_a_payout_after_a_reset_is_forfeited(self, db):
        await db.add_wallet(ALICE, 500)
        marker = await db.stake(ALICE, 500)
        await db.reset_account(ALICE, now=1_000.0)

        assert not await db.pay_winnings(ALICE, 1_000, marker)
        assert (await db.get_account(ALICE)).wallet == economy.STARTING_WALLET

    async def test_a_stake_placed_after_a_reset_still_pays(self, db):
        await db.reset_account(ALICE, now=1_000.0)
        await db.add_wallet(ALICE, 500)
        marker = await db.stake(ALICE, 500)

        assert await db.pay_winnings(ALICE, 1_000, marker)
        assert (await db.get_account(ALICE)).wallet == 1_000

    async def test_a_board_cashed_out_after_a_reset_pays_nothing(self, db, settings, ctx):
        cog = Gambling(FakeBot(db, settings))
        await db.add_wallet(ALICE, 1_000)
        await cog.mines_command.callback(cog, ctx, 1_000, 1)
        [view] = ctx.views

        await db.reset_account(ALICE, now=time.time())
        await view.apply_reveal(next(t for t in range(mines.TILES) if not view.game.is_mine(t)))
        await view.apply_cashout()

        account = await db.get_account(ALICE)
        assert (account.wallet, account.bank) == (economy.STARTING_WALLET, economy.reset_seed(0))
        assert view.voided
        [result] = [field for field in view.embed().fields if field.name == "Result"]
        assert result.value == embeds.VOIDED_LINE

    async def test_the_fresh_account_cannot_double_into_the_old_hand(self, db):
        await db.add_wallet(ALICE, 100)
        marker = await db.stake(ALICE, 100)
        view = BlackjackView(
            db=db,
            game=live_game(),
            player=FakeUser(id=ALICE),
            base_bet=100,
            timezone="UTC",
            reset_marker=marker,
        )
        await db.reset_account(ALICE, now=time.time())
        await db.add_wallet(ALICE, 100)

        problem = await view.apply_double()

        assert problem is not None and "reset" in problem
        assert not view.game.doubled
        assert (await db.get_account(ALICE)).wallet == 100

    async def test_an_instant_win_after_a_reset_says_it_was_forfeited(self, db, settings, ctx):
        cog = Gambling(FakeBot(db, settings))
        await db.add_wallet(ALICE, 100)
        marker = await cog._stake(ctx.author.id, 100)
        await db.reset_account(ALICE, now=time.time())

        with pytest.raises(FlyconomyError) as raised:
            await cog._settle(ctx.author.id, 100, economy.COINFLIP_RETURN, marker)

        assert describe_command_error(raised.value) == embeds.VOIDED_LINE
        assert (await db.get_account(ALICE)).wallet == economy.STARTING_WALLET


class TestTableLimit:
    async def test_a_bet_at_the_limit_is_accepted(self, db, settings, ctx):
        cog = Gambling(FakeBot(db, settings))
        await db.add_wallet(ALICE, settings.max_bet)

        await cog.coinflip.callback(cog, ctx, "heads", settings.max_bet)

        assert ctx.sent

    @pytest.mark.parametrize(("command", "leading"), WAGER_COMMANDS)
    async def test_every_game_refuses_a_bet_over_the_limit(
        self, db, settings, ctx, command, leading
    ):
        cog = Gambling(FakeBot(db, settings))
        await db.add_wallet(ALICE, 10_000_000)
        over = settings.max_bet + 1

        with pytest.raises(BetTooLargeError):
            await getattr(cog, command).callback(cog, ctx, *leading, over)

    @pytest.mark.parametrize(("command", "leading"), WAGER_COMMANDS)
    async def test_a_refused_bet_costs_nothing(self, db, settings, ctx, command, leading):
        cog = Gambling(FakeBot(db, settings))
        await db.add_wallet(ALICE, 10_000_000)
        before = (await db.get_account(ALICE)).wallet

        with pytest.raises(BetTooLargeError):
            await getattr(cog, command).callback(cog, ctx, *leading, settings.max_bet + 1)

        assert (await db.get_account(ALICE)).wallet == before

    async def test_roulette_refuses_an_oversized_stake(self, db, settings, ctx):
        cog = Gambling(FakeBot(db, settings))
        await db.add_wallet(ALICE, 10_000_000)

        with pytest.raises(BetTooLargeError):
            await cog.roulette.callback(cog, ctx, "red", settings.max_bet + 1)

        assert (await db.get_account(ALICE)).wallet == 10_000_000

    async def test_the_limit_is_configurable(self, db, ctx):
        tight = Settings(discord_token="placeholder", max_bet=500)
        cog = Gambling(FakeBot(db, tight))
        await db.add_wallet(ALICE, 10_000)

        with pytest.raises(BetTooLargeError):
            await cog.coinflip.callback(cog, ctx, "heads", 501)

    async def test_the_refusal_names_the_limit(self, db, settings, ctx):
        cog = Gambling(FakeBot(db, settings))
        await db.add_wallet(ALICE, 10_000_000)

        with pytest.raises(BetTooLargeError) as caught:
            await cog.coinflip.callback(cog, ctx, "heads", settings.max_bet + 1)

        message = describe_command_error(caught.value)
        assert message is not None
        assert f"{settings.max_bet:,}" in message

    @pytest.mark.parametrize(
        ("day", "limit"),
        [
            (datetime.date(2026, 12, 30), 100_000),
            (datetime.date(2026, 12, 31), 1_000_000),
            (datetime.date(2027, 1, 1), 100_000),
        ],
    )
    async def test_the_limit_rises_for_the_last_day_only(
        self, db, settings, ctx, monkeypatch, day, limit
    ):
        monkeypatch.setattr(Gambling, "today", lambda _self: day)
        cog = Gambling(FakeBot(db, settings))
        await db.add_wallet(ALICE, 10_000_000)

        with pytest.raises(BetTooLargeError) as caught:
            await cog.coinflip.callback(cog, ctx, "heads", limit + 1)
        assert caught.value.limit == limit
        assert (await db.get_account(ALICE)).wallet == 10_000_000

        await cog.coinflip.callback(cog, ctx, "heads", limit)
        assert (await db.get_account(ALICE)).wallet in {10_000_000 - limit, 10_000_000 + limit}

    def test_the_last_day_never_lowers_a_higher_limit(self):
        assert economy.table_limit(5_000_000, datetime.date(2026, 12, 31)) == 5_000_000


class TestSharedRateLimit:
    """A per-command cooldown can be dodged by rotating between commands, so the
    budget is shared across every game command."""

    @staticmethod
    def _cog(db: Database, settings: Settings, limiter: SlidingWindowLimiter) -> BaseCog:
        return Gambling(FakeBot(db, settings, limiter))

    async def test_actions_within_the_budget_pass(self, db, settings, ctx):
        limiter = SlidingWindowLimiter(rate=6, per=10)
        cog = self._cog(db, settings, limiter)
        for _ in range(6):
            assert await cog.cog_check(ctx) is True

    async def test_the_action_past_the_budget_is_refused(self, db, settings, ctx):
        limiter = SlidingWindowLimiter(rate=2, per=10)
        cog = self._cog(db, settings, limiter)
        await cog.cog_check(ctx)
        await cog.cog_check(ctx)

        with pytest.raises(RateLimitedError):
            await cog.cog_check(ctx)

    async def test_the_budget_is_shared_across_commands(self, db, settings, ctx):
        # Rotating between games must not multiply the allowance.
        limiter = SlidingWindowLimiter(rate=3, per=10)
        gambling = self._cog(db, settings, limiter)
        economy_cog = Gambling(gambling.bot)

        await gambling.cog_check(ctx)
        await economy_cog.cog_check(ctx)
        await gambling.cog_check(ctx)

        with pytest.raises(RateLimitedError):
            await economy_cog.cog_check(ctx)

    async def test_one_member_cannot_lock_out_another(self, db, settings):
        limiter = SlidingWindowLimiter(rate=1, per=10)
        cog = self._cog(db, settings, limiter)

        await cog.cog_check(FakeContext(author=FakeUser(id=ALICE)))
        assert await cog.cog_check(FakeContext(author=FakeUser(id=BOB))) is True

    async def test_the_refusal_tells_the_member_how_long_to_wait(self, db, settings, ctx):
        limiter = SlidingWindowLimiter(rate=1, per=10)
        cog = self._cog(db, settings, limiter)
        await cog.cog_check(ctx)

        with pytest.raises(RateLimitedError) as caught:
            await cog.cog_check(ctx)

        message = describe_command_error(caught.value)
        assert message is not None
        assert "too quickly" in message

    async def test_the_limit_comes_from_settings(self, db):
        configured = Settings(
            discord_token="placeholder", rate_limit_actions=2, rate_limit_seconds=30
        )
        limiter = SlidingWindowLimiter(
            rate=configured.rate_limit_actions, per=configured.rate_limit_seconds
        )
        assert limiter.rate == 2
        assert limiter.per == 30


class TestRefundedCooldownsCannotLoop:
    """`mine` without a miner and `rob` on an empty wallet refund their own
    cooldown, so the shared budget is the only thing stopping a free loop."""

    async def test_mining_without_a_miner_still_spends_budget(self, db, settings, ctx):
        from flyconomy.cogs.mining import Mining

        cog = Mining(FakeBot(db, settings, SlidingWindowLimiter(rate=2, per=10)))

        await cog.cog_check(ctx)
        await cog.cog_check(ctx)
        with pytest.raises(RateLimitedError):
            await cog.cog_check(ctx)

    async def test_robbing_an_empty_wallet_still_spends_budget(self, db, settings, ctx):
        from flyconomy.cogs.economy import Economy

        cog = Economy(FakeBot(db, settings, SlidingWindowLimiter(rate=1, per=10)))

        await cog.cog_check(ctx)
        with pytest.raises(RateLimitedError):
            await cog.cog_check(ctx)


class TestSecurityIsADefenseNotAnIncome:
    """Wallet security is bought, never earned, and never absolute.

    It is the one upgrade that pays nothing back, so the checks here are that
    it stays a sink and that no amount of it ends the interaction it prices.
    """

    async def test_buying_every_level_only_destroys_money(self, db, settings, ctx):
        from flyconomy.cogs.economy import Economy

        cog = Economy(FakeBot(db, settings))
        track = sum(economy.SECURITY_COST.values())
        await db.add_bank(ALICE, track)
        before = (await db.get_account(ALICE)).net_worth

        for _ in economy.SECURITY_COST:
            await cog.secure.callback(cog, ctx)

        after = (await db.get_account(ALICE)).net_worth
        assert after == before - track

    def test_the_top_level_still_leaves_a_wallet_worth_robbing(self):
        # A wallet nobody can rob is a wallet nobody ever banks, which removes
        # the reason `deposit` exists.
        assert economy.rob_success_percent(economy.MAX_SECURITY_LEVEL) > 0

    def test_defense_gets_dearer_as_it_gets_better(self):
        # Each level buys a smaller cut of the remaining risk for more money,
        # so the track cannot be rushed early in a season.
        for level, cost in economy.SECURITY_COST.items():
            if level:
                assert cost > economy.SECURITY_COST[level - 1]

    def test_maxing_out_costs_more_than_a_month_of_capped_dailies(self):
        # The whole track has to be a season-long goal. If it were affordable
        # in a week, everyone would be undisturbed by robbery for most of the
        # year and the wallet would stop being a real risk.
        settings = Settings(discord_token="placeholder")
        assert sum(economy.SECURITY_COST.values()) > settings.max_daily_payout * 30


class TestTransfersOnlyMoveMoney:
    """A taxed transfer redistributes; it must never mint or be farmed.

    Unlike ``secure``, the transfer tax is not a sink -- both halves are paid
    back into the economy. That is only safe because a transfer creates nothing
    on the way in, so the checks here are that the supply never rises and that
    no pair of members, including one holding the creator account, can churn
    transfers into a profit.
    """

    @staticmethod
    async def _supply(db: Database, *users: int) -> int:
        """Total the banks under test plus the pot, which the tax also feeds."""
        balances = [(await db.get_account(user)).bank for user in users]
        return sum(balances) + (await db.lottery_state()).pot

    @pytest.mark.parametrize("amount", [100, 1_000, 100_000, 5_000_000])
    async def test_a_transfer_never_raises_the_money_supply(self, db, amount):
        await db.add_bank(ALICE, amount)
        before = await self._supply(db, ALICE, BOB, CAROL)
        await db.pay(ALICE, BOB, economy.split_transfer(amount), creator_id=CAROL)
        assert await self._supply(db, ALICE, BOB, CAROL) <= before

    async def test_churning_a_transfer_back_and_forth_drains_the_pair(self, db):
        # The funnel that matters: two accounts passing money between them.
        # Each leg is taxed, so the pair strictly loses on every pass.
        await db.add_bank(ALICE, 100_000)
        previous = (await db.get_account(ALICE)).bank + (await db.get_account(BOB)).bank

        sender, recipient = ALICE, BOB
        for _ in range(20):
            amount = (await db.get_account(sender)).bank
            await db.pay(sender, recipient, economy.split_transfer(amount), creator_id=CAROL)
            held = (await db.get_account(ALICE)).bank + (await db.get_account(BOB)).bank
            assert held < previous
            previous = held
            sender, recipient = recipient, sender

    async def test_the_creator_cannot_churn_their_own_tax_into_a_profit(self, db):
        # The creator recovers half the tax, so the worst case is a pair where
        # one of them is the creator. The pot's half is still gone for good.
        await db.add_bank(ALICE, 100_000)
        before = (await db.get_account(ALICE)).bank + (await db.get_account(BOB)).bank

        sender, recipient = ALICE, BOB
        for _ in range(20):
            amount = (await db.get_account(sender)).bank
            await db.pay(sender, recipient, economy.split_transfer(amount), creator_id=ALICE)
            sender, recipient = recipient, sender

        after = (await db.get_account(ALICE)).bank + (await db.get_account(BOB)).bank
        assert after < before

    @pytest.mark.parametrize("amount", [100, 1_000, 100_000, 5_000_000])
    def test_at_least_the_pot_half_is_unrecoverable(self, amount):
        # Pumping the pot to win it back is the other way round to farm this.
        # It costs the whole tax to move half of it into the pot, so a pump is
        # underwater before the draw is even rolled.
        split = economy.split_transfer(amount)
        assert 0 < split.pot_share <= split.tax - split.pot_share

    def test_the_tax_leaves_the_recipient_the_larger_share(self):
        # A tax that took more than it delivered would make `pay` a trap rather
        # than a rail, whatever the configured rate.
        settings = Settings(discord_token="placeholder")
        split = economy.split_transfer(economy.MIN_TRANSFER, settings.transfer_tax_rate)
        assert split.net > split.tax


class TestBountiesOnlyMoveMoney:
    """A bounty is a transfer with a robbery in the middle, so it may not mint.

    The fee is destroyed rather than redistributed, which makes posting one a
    sink, and it must cost at least what ``pay`` does: a cheaper rail would
    send a colluding pair's transfers through bounties on each other instead.
    """

    def test_a_bounty_costs_at_least_what_pay_does(self):
        settings = Settings(discord_token="placeholder")
        assert settings.transfer_tax_rate <= economy.BOUNTY_FEE_RATE

    @pytest.mark.parametrize("amount", [economy.MIN_BOUNTY, 1_000, 100_000, 5_000_000])
    def test_the_fee_is_never_rounded_away(self, amount):
        assert economy.bounty_fee(amount) >= amount * economy.BOUNTY_FEE_RATE > 0

    async def test_posting_and_collecting_a_bounty_never_raises_the_supply(self, db):
        # The colluding pair: Alice pays a bounty on Bob, and Carol (her alt)
        # collects it. The trio ends with less than it started with.
        await db.add_bank(ALICE, 100_000)
        await db.add_wallet(BOB, 1)
        await db.ensure_account(CAROL)

        async def held() -> int:
            accounts = [await db.get_account(user) for user in (ALICE, BOB, CAROL)]
            return sum(a.wallet + a.bank for a in accounts)

        before = await held()
        await db.post_bounty(ALICE, BOB, 100_000)
        await db.steal(CAROL, BOB, 1)

        assert await held() == before - economy.bounty_fee(100_000)


class TestTheTournamentOnlyMovesMoney:
    """The weekly pot is its own fees, so settling it can only shrink the supply.

    And only games against the house set the score: a match is decided by
    another member, so a pair of alts could hand one of them a score by losing
    on purpose, which the house cannot be made to do.
    """

    WEEK = "2026-W41"

    async def test_settling_never_pays_out_more_than_was_paid_in(self, db):
        users = (ALICE, BOB, CAROL)
        for user in users:
            await db.add_bank(user, tournament.ENTRY_FEE)
        before = sum([(await db.get_account(user)).bank for user in users])
        for net, user in enumerate(users):
            await db.join_tournament(user, self.WEEK, now=0.0)
            await db.record_house_play(user, tournament.MIN_WAGERED, net)

        result = await db.settle_tournament(self.WEEK, now=0.0)

        after = sum([(await db.get_account(user)).bank for user in users])
        assert result is not None
        assert after == before - result.cut < before

    async def test_a_won_match_sets_no_score(self, db):
        for user in (ALICE, BOB):
            await db.add_wallet(user, 1_000)
            await db.add_bank(user, tournament.ENTRY_FEE)
            await db.join_tournament(user, self.WEEK, now=0.0)
        hold = await db.open_escrow("tictactoe", ALICE, BOB, 1_000)
        match = build_match(db)(hold.hold_id, (alice(), bob()))

        await match.settle(winner=alice())

        entry = await db.tournament_entry(self.WEEK, ALICE)
        assert entry is not None
        assert (entry.net, entry.wagered) == (0, 0)


class TestGrindingIsNotProfitable:
    """The end-to-end property: playing a lot must not create money."""

    @pytest.mark.parametrize("game", ["coinflip", "rps", "dice", "slots", "war"])
    async def test_a_long_session_does_not_print_money(self, db, settings, ctx, game):
        cog = Gambling(FakeBot(db, settings))
        cog.rng = random.Random(2024)
        stake = 100
        bankroll = 5_000_000
        await db.add_wallet(ALICE, bankroll)

        args = {"coinflip": ("heads",), "rps": ("rock",), "dice": (3,)}.get(game, ())
        for _ in range(4_000):
            ctx.sent.clear()
            # The slots timer is a pacing rule, not the property under test.
            cog._slots_ready.clear()
            await getattr(cog, game).callback(cog, ctx, *args, stake)

        final = (await db.get_account(ALICE)).wallet
        staked = 4_000 * stake
        # Variance is real, so this bounds the edge rather than demanding a loss.
        assert (final - bankroll) / staked < 0.05, f"{game} paid out too well"


class TestTheMarketCannotBeFarmed:
    """The market is the one place a member's money multiplies rather than adds.

    Every casino game here is bounded by having no positive expected value. The
    market is not a game and cannot be bounded that way: the walk mean-reverts
    around a fixed anchor and quotes one price to buyer and seller, so buying
    low and selling high is a round trip that pays every time it completes. What
    bounds it instead is the daily buying limit, which caps a day's gain in
    absolute dollars and so turns a season from exponential into linear.
    """

    async def test_a_purchase_at_the_limit_is_accepted(self, db, settings, ctx):
        cog = Mining(FakeBot(db, settings))
        await db.add_bank(ALICE, settings.max_flx_buy * economy.FLX_PRICE)

        await cog.flx_buy.callback(cog, ctx, settings.max_flx_buy)

        assert (await db.get_account(ALICE)).crypto == settings.max_flx_buy

    async def test_a_purchase_over_the_limit_is_refused(self, db, settings, ctx):
        cog = Mining(FakeBot(db, settings))
        await db.add_bank(ALICE, 10_000_000_000)

        with pytest.raises(DailyBuyLimitError):
            await cog.flx_buy.callback(cog, ctx, settings.max_flx_buy + 1)

    async def test_a_refused_purchase_costs_nothing(self, db, settings, ctx):
        cog = Mining(FakeBot(db, settings))
        await db.add_bank(ALICE, 10_000_000_000)
        before = (await db.get_account(ALICE)).bank

        with pytest.raises(DailyBuyLimitError):
            await cog.flx_buy.callback(cog, ctx, settings.max_flx_buy + 1)

        account = await db.get_account(ALICE)
        assert account.bank == before
        assert account.crypto == 0

    async def test_churning_within_a_day_cannot_dodge_the_limit(self, db, settings, ctx):
        # Buying and selling repeatedly is the farming loop the cap exists to
        # stop. Selling must not hand the allowance back.
        cog = Mining(FakeBot(db, settings))
        await db.add_bank(ALICE, 10_000_000_000)

        for _ in range(5):
            await cog.flx_buy.callback(cog, ctx, settings.max_flx_buy // 5)
            await cog.flx_sell.callback(cog, ctx, None)

        with pytest.raises(DailyBuyLimitError):
            await cog.flx_buy.callback(cog, ctx, 1)

    async def test_an_omitted_amount_is_trimmed_to_the_limit_not_refused(self, db, settings, ctx):
        # "Buy as much as I can" should mean the limit, not an error, or the
        # default becomes unusable for anyone rich enough to hit the cap.
        cog = Mining(FakeBot(db, settings))
        await db.add_bank(ALICE, 10_000_000_000)

        await cog.flx_buy.callback(cog, ctx, None)

        assert (await db.get_account(ALICE)).crypto == settings.max_flx_buy

    async def test_the_limit_is_configurable(self, db, ctx):
        tight = Settings(discord_token="placeholder", max_flx_buy=2)
        cog = Mining(FakeBot(db, tight))
        await db.add_bank(ALICE, 10_000_000)

        with pytest.raises(DailyBuyLimitError):
            await cog.flx_buy.callback(cog, ctx, 3)

    def test_a_day_at_the_limit_is_bounded_in_absolute_dollars(self):
        # The property that makes the season linear: whatever a member is worth,
        # one day of perfect timing is worth at most this, because the bound is
        # coins times the widest possible swing rather than a share of a bank.
        settings = Settings(discord_token="placeholder")
        best = settings.max_flx_buy * (economy.FLX_PRICE_CEILING - economy.FLX_PRICE_FLOOR)
        assert best < economy.DAILY_PAYOUT_CAP * 200

    def test_selling_is_deliberately_uncapped(self):
        # A member can only sell coins they already bought or mined, both of
        # which are bounded, so a sell limit would only strand holdings.
        assert not hasattr(economy, "FLX_DAILY_SELL_CAP")
