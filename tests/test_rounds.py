"""Tests for the two rounds members share: the Derby and the Heist.

The odds are enumerated rather than sampled, since both games are small enough
to. The rounds are driven through their ``apply_*`` and ``advance`` coroutines
against a real database with a controllable clock, so nothing here waits.
"""

from __future__ import annotations

import itertools
import math
import random
from typing import Any

import pytest

from flyconomy import derby, heist
from flyconomy.cogs.gambling import Gambling
from flyconomy.config import Settings
from flyconomy.database import Database
from flyconomy.errors import BetTooLargeError, FlyconomyError
from flyconomy.rounds import DerbyView, HeistView
from tests.conftest import ALICE, BOB, CAROL
from tests.test_cog_behavior import FakeBot, FakeContext, FakeUser
from tests.test_views import _FakeClock

STAKE = 1_000


class Rolls(random.Random):
    """A random source whose ``randrange`` is scripted: low gets through a room."""

    def __init__(self, *rolls: int) -> None:
        super().__init__(1)
        self._rolls = list(rolls)

    def randrange(self, *_args: Any, **_kwargs: Any) -> int:
        return self._rolls.pop(0)


def make(kind: type[Any], db: Database, clock: _FakeClock, rng: random.Random | None = None) -> Any:
    return kind(db=db, rng=rng or random.Random(3), stake=STAKE, timezone="UTC", now=clock)


async def wallet(db: Database, user: int) -> int:
    return (await db.get_account(user)).wallet


async def fund(db: Database, *users: int) -> None:
    for user in users:
        await db.add_wallet(user, STAKE)


class TestDerbyRules:
    def test_the_card_always_adds_up_to_one_winner(self):
        assert sum(derby.CHANCES) == 100

    @pytest.mark.parametrize("chance", derby.CHANCES)
    @pytest.mark.parametrize("stake", [1, 99, 1_000, 1_000_000])
    def test_every_runner_returns_the_same_share_or_less_by_rounding(self, chance, stake):
        returned = derby.payout(stake, derby.Runner("x", chance)) * chance
        assert returned <= stake * derby.RETURN_PERCENT
        assert returned > stake * derby.RETURN_PERCENT - chance

    def test_the_winner_is_drawn_from_the_odds_on_the_card(self):
        rng = random.Random(5)
        race = derby.Race.card(rng)
        wins = [0] * len(race.runners)
        for _ in range(20_000):
            wins[race.run(rng)] += 1
        for runner, count in zip(race.runners, wins, strict=True):
            assert count / 200 == pytest.approx(runner.chance, abs=1.5)

    def test_the_running_agrees_with_the_result(self):
        rng = random.Random(6)
        for _ in range(200):
            race = derby.Race.card(rng)
            winner = race.run(rng)
            assert race.order()[0] == winner
            assert race.position(winner, derby.RACE_SECONDS) == 1.0
            assert race.position(winner, 0) == 0.0
            assert all(list(s) == sorted(s) for s in race.splits)


class TestHeistRules:
    @pytest.mark.parametrize("rooms", range(1, len(heist.ROOMS) + 1))
    def test_every_plan_returns_the_same_share(self, rooms):
        for path in itertools.product(heist.ROUTES, repeat=rooms):
            works = math.prod(heist.ROUTES[r] / 100 for r in path)
            returned = works * heist.payout(1_000_000, path) / 1_000_000
            assert returned == pytest.approx(heist.RETURN_PERCENT / 100, abs=1e-5)
            assert works * heist.payout(1, path) < 1

    def test_the_top_prize_is_bounded(self):
        assert heist.multiplier(["loud"] * len(heist.ROOMS)) < 20

    def test_a_tie_goes_quiet(self):
        game = heist.Game()
        for user in (ALICE, BOB):
            game.join(user)
        game.votes = {ALICE: "loud", BOB: "quiet"}
        assert game.chosen_route() == "quiet"


class TestDerby:
    async def test_a_race_pays_its_winner_and_nobody_else(self, db: Database):
        clock = _FakeClock()
        view = make(DerbyView, db, clock)
        await fund(db, ALICE, BOB)
        # A twin of the race's own generator, one draw behind, gives the result away.
        twin = random.Random()
        twin.setstate(view.rng.getstate())
        winner = derby.Race(view.race.runners).run(twin)
        assert await view.apply_bet(FakeUser(ALICE), winner, STAKE) is None
        assert await view.apply_bet(FakeUser(BOB), (winner + 1) % 6, STAKE) is None

        clock.advance(derby.BETTING_SECONDS)
        await view.advance()
        assert view.race.winner == winner
        assert await wallet(db, ALICE) == 0, "paid before the race was run"
        assert "won" not in (view.embed().description or "").lower()

        clock.advance(derby.RACE_SECONDS)
        await view.advance()
        await view.advance()

        assert view.is_finished()
        assert await wallet(db, ALICE) == derby.payout(STAKE, view.race.runners[winner])
        assert await wallet(db, BOB) == 0
        assert (await db.career(ALICE))["derby_wins"] == 1
        assert await db.refund_all_wagers() == 0

    async def test_a_second_bet_or_a_late_one_is_refused(self, db: Database):
        clock = _FakeClock()
        view = make(DerbyView, db, clock)
        await fund(db, ALICE, BOB)
        assert await view.apply_bet(FakeUser(ALICE), 0, STAKE // 2) is None
        assert "already" in await view.apply_bet(FakeUser(ALICE), 1, STAKE // 2)
        clock.advance(derby.BETTING_SECONDS)
        assert "closed" in await view.apply_bet(FakeUser(BOB), 0, STAKE)
        assert await wallet(db, ALICE) == STAKE // 2
        assert await wallet(db, BOB) == STAKE

    async def test_a_race_nobody_backs_is_called_off(self, db: Database):
        clock = _FakeClock()
        view = make(DerbyView, db, clock)
        clock.advance(derby.BETTING_SECONDS)
        await view.advance()
        assert view.is_finished()
        assert view.race.winner is None
        view.embed()

    async def test_a_restart_refunds_a_bet(self, db: Database):
        view = make(DerbyView, db, _FakeClock())
        await fund(db, ALICE)
        await view.apply_bet(FakeUser(ALICE), 0, STAKE)
        view.cancel()
        await db.refund_all_wagers()
        assert await wallet(db, ALICE) == STAKE


class TestHeist:
    async def crew(self, db: Database, rng: random.Random, *users: int) -> tuple[Any, _FakeClock]:
        clock = _FakeClock()
        view = make(HeistView, db, clock, rng)
        await fund(db, *users)
        for user in users:
            assert await view.apply_join(FakeUser(user), STAKE) is None
        assert await view.apply_vote(users[0], "quiet") is not None, "voted in the lobby"
        clock.advance(heist.LOBBY_SECONDS)
        await view.advance()
        return view, clock

    async def test_walking_out_pays_the_rooms_so_far_and_an_alarm_takes_the_rest(
        self, db: Database
    ):
        view, _ = await self.crew(db, Rolls(0, 99), ALICE, BOB)
        assert "nothing to walk out" in await view.apply_leave(ALICE)
        await view.apply_vote(ALICE, "quiet")
        await view.apply_vote(BOB, "quiet")
        assert view.game.path == ["quiet"]

        assert await view.apply_leave(ALICE) is None
        await view.apply_vote(BOB, "loud")
        view.embed()

        assert view.is_finished()
        assert await wallet(db, ALICE) == heist.payout(STAKE, ["quiet"])
        assert await wallet(db, BOB) == 0
        assert (await db.career(ALICE))["getaways"] == 1

    async def test_cracking_the_vault_pays_everyone_inside_once(self, db: Database):
        view, _ = await self.crew(db, Rolls(0, 0, 0, 0, 0), ALICE)
        for _ in heist.ROOMS:
            assert await view.apply_vote(ALICE, "loud") is None
        view.embed()

        assert view.is_finished()
        assert await wallet(db, ALICE) == heist.payout(STAKE, ["loud"] * 5)
        assert "not inside" in await view.apply_leave(ALICE) or view.is_finished()
        assert await wallet(db, ALICE) == heist.payout(STAKE, ["loud"] * 5)
        career = await db.career(ALICE)
        assert (career["vaults"], career["loud_vaults"]) == (1, 1)
        assert "crew_vaults" not in career

    async def test_someone_who_never_picks_tags_along_then_walks(self, db: Database):
        view, clock = await self.crew(db, Rolls(0, 0), ALICE, BOB)
        await view.apply_vote(ALICE, "quiet")
        clock.advance(heist.DECISION_SECONDS)
        await view.advance()
        assert view.game.inside == [ALICE, BOB]

        await view.apply_vote(ALICE, "quiet")
        clock.advance(heist.DECISION_SECONDS)
        await view.advance()
        assert view.game.inside == [ALICE]
        assert await wallet(db, BOB) == heist.payout(STAKE, ["quiet"])

    async def test_a_full_or_departed_crew_takes_nobody_else(self, db: Database):
        view, _ = await self.crew(db, Rolls(), ALICE)
        await fund(db, CAROL)
        assert "gone in" in await view.apply_join(FakeUser(CAROL), STAKE)
        assert await wallet(db, CAROL) == STAKE


class TestCommands:
    @pytest.fixture
    def cog(self, db: Database) -> Any:
        cog = Gambling(FakeBot(db, Settings(discord_token="placeholder")))  # type: ignore[arg-type]
        yield cog
        for live in (cog.live_derby, cog.live_heist):
            if live is not None:
                live.cancel()

    async def test_calling_a_race_stakes_nothing_and_a_runner_does(self, cog, db: Database):
        await fund(db, ALICE)
        ctx = FakeContext(author=FakeUser(ALICE))
        await cog.derby_command.callback(cog, ctx, STAKE)
        assert await wallet(db, ALICE) == STAKE
        assert len(ctx.views) == 1

        await cog.derby_command.callback(cog, ctx, STAKE)
        assert "Pick a runner" in ctx.last
        await cog.derby_command.callback(cog, ctx, STAKE, 3)
        assert await wallet(db, ALICE) == 0
        assert cog.live_derby.seats[ALICE].lane == 2

    async def test_a_second_heist_joins_the_first(self, cog, db: Database):
        await fund(db, ALICE, BOB)
        await cog.heist_command.callback(cog, FakeContext(author=FakeUser(ALICE)), STAKE)
        await cog.heist_command.callback(cog, FakeContext(author=FakeUser(BOB)), STAKE)
        assert list(cog.live_heist.seats) == [ALICE, BOB]

    async def test_a_stake_nobody_can_cover_opens_nothing(self, cog, db: Database):
        with pytest.raises(FlyconomyError):
            await cog.join_heist(FakeUser(ALICE), STAKE, None)
        assert cog.live_heist is None

    async def test_the_table_limit_covers_both(self, cog, db: Database):
        over = cog.table_limit + 1
        await db.add_wallet(ALICE, over)
        with pytest.raises(BetTooLargeError):
            await cog.open_derby(over, None)
        with pytest.raises(BetTooLargeError):
            await cog.join_heist(FakeUser(ALICE), over, None)
        await cog.open_derby(STAKE, None)
        with pytest.raises(BetTooLargeError):
            await cog.back_runner(FakeUser(ALICE), 0, over)
        assert await wallet(db, ALICE) == over
