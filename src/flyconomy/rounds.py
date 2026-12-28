"""Rounds several members bet on together: the Derby and the Heist.

Both are house games. Everyone stakes their own money at the house's odds and
is paid by the house, so unlike a jackpot or a match nobody here can hand
anybody else a result. What is shared is the clock and the outcome.

:class:`RoundView` holds the money and the clock for both, and like the match
views it knows nothing about either game. Three things about it matter:

* **Every stake is a held wager**, so a restart mid-round refunds it at
  startup, and a reset or purge forfeits it, exactly as for a mines board.
* **Each seat settles once.** The tick, a button and the website can all reach
  the same moment, so a seat records what it was paid before the money moves.
* **Phases end by the clock, not by the tick.** Whoever looks next, whether
  that is the tick or a page polling, moves the round on through
  :meth:`RoundView.advance`.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final

import discord
from discord.ext import tasks

from flyconomy import derby, embeds, heist
from flyconomy.database import Database
from flyconomy.errors import InsufficientFundsError
from flyconomy.ratelimit import SlidingWindowLimiter
from flyconomy.views import announce_achievements, settle_house_wager

log = logging.getLogger(__name__)

#: How often a live round is redrawn in Discord. Cosmetic: see the module docstring.
TICK_SECONDS: Final = 3.0


@dataclass(slots=True)
class Seat:
    """One member's stake in a round.

    Attributes:
        player: The member.
        stake: Dollars staked, already debited.
        wager_id: What :meth:`Database.hold_wager` returned.
        reset_marker: Likewise, so a payout never lands in an account reset since.
        lane: The runner backed, in a race.
        paid: Dollars credited back, or ``None`` until the seat is settled.
    """

    player: discord.abc.User
    stake: int
    wager_id: int
    reset_marker: float | None
    lane: int = 0
    paid: int | None = None


class RoundView(discord.ui.View):
    """A round against the house that any member may join.

    Attributes:
        stake: What the message's own buttons stake. Whoever opened the round
            chose it, and the command checked it against the table limit.
        seats: Everyone in the round, in the order they joined.
        message: The message the round lives on, or ``None`` if it was opened
            from the website with no channel to post in.
    """

    #: The game's name in the website's feed.
    game_key: str

    def __init__(
        self,
        *,
        db: Database,
        rng: random.Random,
        stake: int,
        timezone: str,
        rake: float = 0.0,
        creator_tax_rate: float = 0.0,
        creator_tax_user_id: int | None = None,
        limiter: SlidingWindowLimiter | None = None,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        """Open the round. Arguments are those of :class:`views.JackpotView`."""
        # No view timeout: Discord restarts that clock on every press, and the
        # round has its own. The tick swallows its errors so it cannot die.
        super().__init__(timeout=None)
        self.db = db
        self.rng = rng
        self.stake = stake
        self.timezone = timezone
        self.rake = rake
        self.creator_tax_rate = creator_tax_rate
        self.creator_tax_user_id = creator_tax_user_id
        self.limiter = limiter
        self.now = now
        self.opened_at = now()
        self.seats: dict[int, Seat] = {}
        self.message: discord.Message | None = None
        # Held across every change of state, so a stake cannot land between a
        # phase ending and the round acting on it.
        self._lock = asyncio.Lock()
        self._announcing: set[asyncio.Task[None]] = set()

    # ------------------------------------------------------- each game's own --

    def embed(self) -> discord.Embed:
        """Return the embed for the round as it stands."""
        raise NotImplementedError

    def is_open(self) -> bool:
        """Whether the round is still taking stakes."""
        raise NotImplementedError

    async def _advance(self) -> None:
        """Move the round on if the clock says so. Called with the lock held."""
        raise NotImplementedError

    def _refresh_buttons(self) -> None:
        """Enable and disable the buttons to match the round."""
        raise NotImplementedError

    # -------------------------------------------------------------- shared --

    async def advance(self) -> None:
        """Bring the round up to date with the clock."""
        async with self._lock:
            if not self.is_finished():
                await self._advance()
            self._refresh_buttons()

    async def _sit(self, player: discord.abc.User, stake: int, lane: int = 0) -> str | None:
        """Take a member's stake. Called with the lock held.

        Returns:
            ``None`` once they are in, or why they are not.
        """
        if player.id in self.seats:
            return "You are already in this one. Everyone stakes once."
        try:
            wager, marker = await self.db.hold_wager(player.id, stake)
        except InsufficientFundsError as exc:
            return (
                f"A stake of {embeds.money(stake)} is more than your wallet holds "
                f"({embeds.money(exc.available)})."
            )
        self.seats[player.id] = Seat(player, stake, wager, marker, lane)
        return None

    async def _settle_seat(self, seat: Seat, amount: int, **feats: int) -> None:
        """Pay a seat out, once. A failure is logged so the others still settle."""
        if seat.paid is not None:
            return
        seat.paid = amount
        try:
            seat.paid = await settle_house_wager(
                self.db,
                seat.player.id,
                seat.stake,
                amount,
                reset_marker=seat.reset_marker,
                wager_id=seat.wager_id,
                timezone=self.timezone,
                rake=self.rake,
                creator_tax_rate=self.creator_tax_rate,
                creator_tax_user_id=self.creator_tax_user_id,
                game=self.game_key,
                **feats,
            )
        except Exception:
            log.exception("Could not settle %s's stake in a round", seat.player.id)
            return
        if self.message is not None:
            task = asyncio.create_task(
                announce_achievements(self.db, seat.player, self.message.channel)
            )
            self._announcing.add(task)
            task.add_done_callback(self._announcing.discard)

    def start_ticking(self) -> None:
        """Begin keeping the round to its clock."""
        self._tick.start()

    def cancel(self) -> None:
        """Drop the round for a shutdown, leaving its stakes for the startup refund."""
        self._tick.cancel()
        self.stop()

    @tasks.loop(seconds=TICK_SECONDS)
    async def _tick(self) -> None:
        """Move the round on and redraw it, until it is over."""
        try:
            await self.advance()
        except Exception:
            log.exception("A round could not move on; trying again next tick")
            return
        finished = self.is_finished()
        await self.redraw()
        if finished:
            self._tick.stop()

    async def redraw(self) -> None:
        """Edit the round's message in place, best effort."""
        if self.message is None:
            return
        try:
            await self.message.edit(embed=self.embed(), view=self)
        except discord.HTTPException:
            log.warning("Could not redraw a live round", exc_info=True)

    def _spend_budget(self, user_id: int) -> str | None:
        """Charge a press that stakes money against the shared action budget."""
        wait = self.limiter.acquire(user_id) if self.limiter is not None else 0
        if wait:
            return f"You are acting too quickly. Try again in {max(1, round(wait))} seconds."
        return None

    async def _answer(self, interaction: discord.Interaction, problem: str | None) -> None:
        """Redraw after a press, or tell the member privately why it did nothing."""
        if problem is not None:
            await interaction.response.send_message(
                embed=embeds.error_embed(problem), ephemeral=True
            )
            return
        await interaction.response.edit_message(embed=self.embed(), view=self)


class _RunnerButton(discord.ui.Button["DerbyView"]):
    """Backs one runner at the race's own stake."""

    def __init__(self, lane: int, runner: derby.Runner) -> None:
        super().__init__(
            label=f"{lane + 1}. {runner.name}",
            style=discord.ButtonStyle.primary,
            custom_id=f"derby:{lane}",
            row=lane // 3,
        )
        self.lane = lane

    async def callback(self, interaction: discord.Interaction) -> None:
        """Stake the race's amount on this runner."""
        view = self.view
        assert view is not None  # noqa: S101 - a button is only pressed on its view
        problem = view._spend_budget(interaction.user.id)
        if problem is None:
            problem = await view.apply_bet(interaction.user, self.lane, view.stake)
        await view._answer(interaction, problem)


class DerbyView(RoundView):
    """A race: a card, a betting window, and the running of it.

    Opening one stakes nothing, because nobody can pick a runner before they
    have seen the card.
    """

    game_key = "derby"

    def __init__(self, **kwargs: Any) -> None:
        """Draw up the card and open the betting."""
        super().__init__(**kwargs)
        self.race = derby.Race.card(self.rng)
        for lane, runner in enumerate(self.race.runners):
            self.add_item(_RunnerButton(lane, runner))

    def seconds_left(self) -> float:
        """Seconds until betting closes, never below zero."""
        return max(0.0, self.opened_at + derby.BETTING_SECONDS - self.now())

    def elapsed(self) -> float:
        """Seconds since the gates opened, zero while betting is open."""
        return max(0.0, self.now() - self.opened_at - derby.BETTING_SECONDS)

    def is_open(self) -> bool:
        """Whether a bet can still be placed."""
        return not self.is_finished() and self.race.winner is None and self.seconds_left() > 0

    def embed(self) -> discord.Embed:
        """Return the card, the race, or the result."""
        return embeds.derby_embed(
            self.race,
            [(s.player, s.lane, s.stake, s.paid) for s in self.seats.values()],
            self.timezone,
            stake=self.stake,
            seconds_left=self.seconds_left(),
            elapsed=self.elapsed(),
            finished=self.is_finished(),
        )

    def _refresh_buttons(self) -> None:
        """Close the window once betting has."""
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = not self.is_open()

    async def apply_bet(self, player: discord.abc.User, lane: int, stake: int) -> str | None:
        """Back a runner. The caller checks ``stake`` against the table limit.

        Returns:
            ``None`` on success, or a message explaining the refusal.
        """
        async with self._lock:
            if not self.is_open():
                return "Betting has closed on that race. Catch the next one."
            return await self._sit(player, stake, lane)

    async def _advance(self) -> None:
        """Run the race once betting closes, and pay it out once it has finished."""
        if self.seconds_left() > 0:
            return
        if not self.seats:
            self.stop()
            return
        if self.race.winner is None:
            self.race.run(self.rng)
        if self.elapsed() < derby.RACE_SECONDS:
            return
        winner = self.race.winner
        assert winner is not None  # noqa: S101 - run just above
        runner = self.race.runners[winner]
        for seat in list(self.seats.values()):
            if seat.lane == winner:
                await self._settle_seat(
                    seat,
                    derby.payout(seat.stake, runner),
                    derby_wins=1,
                    derby_longshots=int(runner.chance == min(derby.CHANCES)),
                )
            else:
                await self._settle_seat(seat, 0)
        self.stop()


class HeistView(RoundView):
    """A heist: a crew gathers, then argues its way through five rooms."""

    game_key = "heist"

    def __init__(self, **kwargs: Any) -> None:
        """Open the crew. The opener joins straight after, like everyone else."""
        super().__init__(**kwargs)
        self.game = heist.Game()
        #: When the crew arrived at the room it is outside, or ``None`` in the lobby.
        self.arrived_at: float | None = None
        self._refresh_buttons()

    def seconds_left(self) -> float:
        """Seconds until the crew goes in, or until it must have picked a route."""
        if self.arrived_at is None:
            return max(0.0, self.opened_at + heist.LOBBY_SECONDS - self.now())
        return max(0.0, self.arrived_at + heist.DECISION_SECONDS - self.now())

    def is_open(self) -> bool:
        """Whether the crew is still gathering."""
        return not self.is_finished() and self.arrived_at is None and self.seconds_left() > 0

    def embed(self) -> discord.Embed:
        """Return the crew, the rooms, or how it ended."""
        return embeds.heist_embed(
            self.game,
            [(s.player, s.stake, s.paid) for s in self.seats.values()],
            self.timezone,
            stake=self.stake,
            seconds_left=self.seconds_left(),
            lobby=self.arrived_at is None,
        )

    def _refresh_buttons(self) -> None:
        """Offer Join in the lobby, and the routes and the way out after it."""
        lobby = self.arrived_at is None
        over = self.is_finished()
        self.join.disabled = over or not lobby or len(self.seats) >= heist.MAX_CREW
        self.quiet.disabled = self.loud.disabled = over or lobby
        # Before the first room there is nothing in the bag to walk out with.
        self.leave.disabled = over or not self.game.path

    async def apply_join(self, player: discord.abc.User, stake: int) -> str | None:
        """Join the crew. The caller checks ``stake`` against the table limit.

        Returns:
            ``None`` on success, or a message explaining the refusal.
        """
        async with self._lock:
            if not self.is_open():
                return "That crew has already gone in. Catch the next one."
            if len(self.seats) >= heist.MAX_CREW:
                return f"That crew is full at {heist.MAX_CREW}."
            problem = await self._sit(player, stake)
            if problem is None:
                self.game.join(player.id)
            self._refresh_buttons()
            return problem

    async def apply_vote(self, user_id: int, route: heist.Route) -> str | None:
        """Pick a route for the next room. Everyone having picked sends the crew in.

        Returns:
            ``None`` on success, or a message explaining the refusal.
        """
        async with self._lock:
            # The clock first, so a pick cannot land in a room already decided.
            await self._advance()
            if self.is_finished() or self.arrived_at is None:
                return "There is nothing to pick right now."
            if user_id not in self.game.inside:
                return "You are not inside."
            self.game.votes[user_id] = route
            if not self.game.undecided():
                await self._enter()
            self._refresh_buttons()
            return None

    async def apply_leave(self, user_id: int) -> str | None:
        """Walk out with what the crew has so far.

        Returns:
            ``None`` on success, or a message explaining the refusal.
        """
        async with self._lock:
            await self._advance()
            if self.is_finished() or user_id not in self.game.inside:
                return "You are not inside."
            if not self.game.path:
                return "There is nothing to walk out with until you are through the first room."
            await self._walk_out(user_id)
            if self.game.finished:
                self.stop()
            elif not self.game.undecided():
                await self._enter()
            self._refresh_buttons()
            return None

    async def _walk_out(self, user_id: int) -> None:
        """Pay one member what the rooms so far are worth, and let them go."""
        self.game.leave(user_id)
        seat = self.seats[user_id]
        await self._settle_seat(seat, heist.payout(seat.stake, self.game.path), getaways=1)

    async def _advance(self) -> None:
        """Go in once the lobby closes, and on once a room's time is up."""
        if self.seconds_left() > 0:
            return
        if self.arrived_at is None:
            if not self.seats:
                self.stop()
                return
            self.arrived_at = self.now()
            return
        # Someone who never picked is taken to have had enough: they walk out
        # with their share rather than lose it to a decision they did not
        # make. At the first room there is no share yet, so they tag along.
        if self.game.path:
            for user_id in self.game.undecided():
                await self._walk_out(user_id)
        if self.game.finished:
            self.stop()
            return
        await self._enter()

    async def _enter(self) -> None:
        """Take the crew through the next room, settling whoever that decides."""
        through = self.game.advance(self.rng)
        self.arrived_at = self.now()
        inside = list(self.game.inside)
        if not through:
            for user_id in inside:
                await self._settle_seat(self.seats[user_id], 0)
        elif self.game.cracked:
            for user_id in inside:
                seat = self.seats[user_id]
                await self._settle_seat(
                    seat,
                    heist.payout(seat.stake, self.game.path),
                    getaways=1,
                    vaults=1,
                    crew_vaults=int(len(inside) >= heist.CREW_JOB),
                    loud_vaults=int(all(route == "loud" for route in self.game.path)),
                )
        if self.game.finished:
            self.stop()

    # ------------------------------------------------------------- buttons --

    @discord.ui.button(label="Join", style=discord.ButtonStyle.success, custom_id="heist:join")
    async def join(
        self, interaction: discord.Interaction, _button: discord.ui.Button[HeistView]
    ) -> None:
        """Join the crew at the opener's stake."""
        problem = self._spend_budget(interaction.user.id)
        if problem is None:
            problem = await self.apply_join(interaction.user, self.stake)
        await self._answer(interaction, problem)

    @discord.ui.button(
        label=f"Quiet ({heist.ROUTES['quiet']}%)",
        style=discord.ButtonStyle.primary,
        custom_id="heist:quiet",
    )
    async def quiet(
        self, interaction: discord.Interaction, _button: discord.ui.Button[HeistView]
    ) -> None:
        """Pick the quiet route."""
        await self._answer(interaction, await self.apply_vote(interaction.user.id, "quiet"))

    @discord.ui.button(
        label=f"Loud ({heist.ROUTES['loud']}%)",
        style=discord.ButtonStyle.danger,
        custom_id="heist:loud",
    )
    async def loud(
        self, interaction: discord.Interaction, _button: discord.ui.Button[HeistView]
    ) -> None:
        """Pick the loud route."""
        await self._answer(interaction, await self.apply_vote(interaction.user.id, "loud"))

    @discord.ui.button(
        label="Walk out", style=discord.ButtonStyle.secondary, custom_id="heist:leave"
    )
    async def leave(
        self, interaction: discord.Interaction, _button: discord.ui.Button[HeistView]
    ) -> None:
        """Take the money and go."""
        await self._answer(interaction, await self.apply_leave(interaction.user.id))
