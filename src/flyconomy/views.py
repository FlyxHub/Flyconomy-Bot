"""Interactive message components.

The button callbacks here do as little as possible: each one advances the hand
through an ``apply_*`` coroutine that takes no :class:`discord.Interaction`, then
redraws the message. Keeping the rules and the money out of the callbacks is
what makes the view testable without a gateway connection.
"""

from __future__ import annotations

import asyncio
import datetime
import logging
import random
import time
from collections.abc import Callable
from zoneinfo import ZoneInfo

import discord
from discord.ext import tasks

from flyconomy import achievements, blackjack, crash, embeds, events, jackpot, mines, tictactoe
from flyconomy.database import Database, JackpotState
from flyconomy.errors import InsufficientFundsError
from flyconomy.ratelimit import SlidingWindowLimiter

log = logging.getLogger(__name__)


async def split_house_take(
    db: Database,
    house_take: int,
    *,
    rake: float,
    creator_tax_rate: float,
    creator_tax_user_id: int | None,
) -> None:
    """Split the house's take between the lottery pot and the creator tax.

    The one copy of this split, shared by every view that settles a wager and
    by ``BaseCog.rake``. The remainder after both shares is destroyed; the
    creator tax is carved out of that destroyed portion rather than added on
    top, so the total taken from a loss does not change.

    Args:
        db: Open database.
        house_take: What the house won, negative when the player won. A player
            win contributes to neither share, and neither is ever clawed back.
        rake: Share of the take sent to the lottery pot.
        creator_tax_rate: Share of the take credited to the creator's bank.
        creator_tax_user_id: The creator, or ``None`` to disable the tax.
    """
    share = int(house_take * rake)
    if share > 0:
        await db.add_to_pot(share)

    if creator_tax_user_id is not None:
        cut = int(house_take * creator_tax_rate)
        if cut > 0:
            await db.add_bank(creator_tax_user_id, cut)
            db.creator_fees += cut


async def settle_house_wager(
    db: Database,
    user_id: int,
    stake: int,
    amount: int,
    *,
    reset_marker: float | None,
    wager_id: int | None,
    timezone: str,
    rake: float,
    creator_tax_rate: float,
    creator_tax_user_id: int | None,
    game: str,
    **feats: int,
) -> int:
    """Settle one held wager against the house: pay it, score it, rake it.

    The credit goes through :meth:`Database.pay_winnings`, so a wager whose
    account was reset after it was staked pays nothing and the house keeps the
    stake: the fresh account did not stake it.

    Args:
        db: Open database.
        user_id: Whoever staked it.
        stake: Everything staked.
        amount: Dollars the wager returns, zero for a loss.
        reset_marker: What :meth:`Database.stake` returned for it.
        wager_id: What :meth:`Database.hold_wager` returned for it.
        timezone: IANA timezone, for the badges earned by the hour or the day.
        rake: See :func:`split_house_take`, as for the two below.
        creator_tax_rate: See :func:`split_house_take`.
        creator_tax_user_id: See :func:`split_house_take`.
        game: What was played, for the website's feed.
        feats: Career counters this result earns, such as ``naturals=1``.

    Returns:
        Dollars actually credited: ``amount``, or zero if it was forfeited.
    """
    if amount:
        if not await db.pay_winnings(user_id, amount, reset_marker, wager_id):
            amount = 0
            feats = {}
    elif wager_id is not None:
        await db.release_wager(wager_id)
    when = datetime.datetime.now(ZoneInfo(timezone))
    await db.record_house_play(
        user_id, stake, amount, game=game, **achievements.bet_feats(stake, when), **feats
    )
    await split_house_take(
        db,
        stake - amount,
        rake=rake,
        creator_tax_rate=creator_tax_rate,
        creator_tax_user_id=creator_tax_user_id,
    )
    return amount


async def announce_achievements(
    db: Database, user: discord.abc.User, channel: discord.abc.Messageable
) -> None:
    """Award whatever ``user`` has newly reached, and say so in ``channel``.

    Best effort: a badge is worth nothing, so failing to award or announce one
    is logged and never allowed to fail the command or round that earned it.
    """
    try:
        unlocked = await db.claim_achievements(user.id, time.time())
        if unlocked:
            await channel.send(embeds.unlocked_text(user, unlocked))
    except Exception:
        log.exception("Could not award achievements to %s", user.id)


#: Announcements still sending, held so the event loop cannot drop them.
_announcing: set[asyncio.Task[None]] = set()


class _PlayerView(discord.ui.View):
    """A view only its own player may press, which every one-player game is."""

    player: discord.abc.User
    db: Database
    message: discord.Message | None
    timezone: str
    rake: float
    creator_tax_rate: float
    creator_tax_user_id: int | None
    #: What :meth:`Database.stake` returned when the round was staked.
    reset_marker: float | None
    #: What :meth:`Database.hold_wager` returned, so a restart can refund the
    #: stake. Set by the command once the round is staked.
    wager_id: int | None = None
    #: Whether the account was reset mid-round, so the payout was forfeited.
    voided = False
    #: The game's name in the website's feed and addresses.
    game_key: str
    #: What to call the game when someone else presses, as in "not your hand".
    _owned: str = "round"

    async def _pay_out(self, stake: int, amount: int, **feats: int) -> None:
        """Credit ``amount`` back on a decided round and rake the house's take.

        Args:
            stake: Everything staked on the round.
            amount: Dollars the round returns, zero for a loss.
            feats: See :func:`settle_house_wager`.
        """
        paid = await settle_house_wager(
            self.db,
            self.player.id,
            stake,
            amount,
            reset_marker=self.reset_marker,
            wager_id=self.wager_id,
            timezone=self.timezone,
            rake=self.rake,
            creator_tax_rate=self.creator_tax_rate,
            creator_tax_user_id=self.creator_tax_user_id,
            game=self.game_key,
            **feats,
        )
        self.voided = paid != amount
        # A round decided on the deal has no message yet; the member's next
        # command announces what it earned instead. In the background, because
        # this runs before the deciding press is answered, and a channel send
        # queued behind the channel's rate limit held that answer up with it.
        if self.message is not None:
            task = asyncio.create_task(
                announce_achievements(self.db, self.player, self.message.channel)
            )
            _announcing.add(task)
            task.add_done_callback(_announcing.discard)

    def _mark(self, embed: discord.Embed) -> discord.Embed:
        """Say so on the embed when the round was voided by a reset."""
        return embeds.mark_voided(embed) if self.voided else embed

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        """Let only the player press, and tell anyone else why nothing happened.

        Args:
            interaction: The button press.

        Returns:
            Whether the press should be handled.
        """
        if interaction.user.id == self.player.id:
            return True
        await interaction.response.send_message(
            embed=embeds.error_embed(f"That is not your {self._owned}."), ephemeral=True
        )
        return False


class BlackjackView(_PlayerView):
    """Hit, stand, and double-down buttons for one hand of blackjack.

    The view owns settling the hand, and guards against paying out twice if a
    click and the timeout race each other.

    Attributes:
        game: The hand in play.
        message: The message the buttons live on, set by the caller after
            sending so the timeout can redraw it.
    """

    _owned = "hand"
    game_key = "blackjack"

    def __init__(
        self,
        *,
        db: Database,
        game: blackjack.Game,
        player: discord.abc.User,
        base_bet: int,
        timezone: str,
        rake: float = 0.0,
        creator_tax_rate: float = 0.0,
        creator_tax_user_id: int | None = None,
        reset_marker: float | None = None,
    ) -> None:
        """Build a view for a freshly dealt hand.

        Args:
            db: Open database, used to credit the payout.
            game: The dealt hand.
            player: The member who owns the hand. Nobody else may press.
            base_bet: The opening stake, which is also what a double down costs.
            timezone: IANA timezone for the embed timestamp.
            rake: Share of the house's take on this hand to send to the lottery
                pot. Signed, but a hand the player wins contributes nothing and
                never pulls the pot back down.
            creator_tax_rate: Share of the house's take on this hand to send to
                ``creator_tax_user_id``, carved out of what ``rake`` leaves for
                destruction. Ignored when that user ID is unset.
            creator_tax_user_id: Bank account credited with the creator tax, or
                ``None`` to disable it outright.
            reset_marker: What :meth:`Database.stake` returned for this
                hand, so a payout never lands in an account reset since.
        """
        super().__init__(timeout=blackjack.DECISION_TIMEOUT_SECONDS)
        self.db = db
        self.game = game
        self.player = player
        self.base_bet = base_bet
        self.timezone = timezone
        self.rake = rake
        self.creator_tax_rate = creator_tax_rate
        self.creator_tax_user_id = creator_tax_user_id
        self.reset_marker = reset_marker
        self.message: discord.Message | None = None
        self._settled = False
        self._refresh_buttons()

    # ----------------------------------------------------------- rendering --

    def embed(self) -> discord.Embed:
        """Return the embed for the hand as it currently stands."""
        return self._mark(embeds.blackjack_embed(self.game, self.player, self.timezone))

    def result_line(self) -> str | None:
        """The embed's Result line, or ``None`` while the hand is live."""
        if not self.game.finished:
            return None
        return embeds.VOIDED_LINE if self.voided else embeds.blackjack_result_line(self.game)

    def _refresh_buttons(self) -> None:
        """Enable or disable each button to match the state of the hand."""
        finished = self.game.finished
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                if child.custom_id == "blackjack:double":
                    child.disabled = not self.game.can_double
                else:
                    child.disabled = finished

    # ------------------------------------------------------------- actions --

    async def settle(self) -> None:
        """Credit the payout once the hand is decided.

        Safe to call more than once: only the first call after the hand
        finishes moves money.
        """
        if not self.game.finished or self._settled:
            return
        self._settled = True

        assert self.game.outcome is not None  # noqa: S101 - guarded by `finished`
        amount = blackjack.payout(self.game.stake, self.game.outcome)
        natural = self.game.outcome is blackjack.Outcome.PLAYER_BLACKJACK
        await self._pay_out(self.game.stake, amount, naturals=int(natural))
        self.stop()

    async def apply_hit(self) -> None:
        """Draw one card, settling if that ends the hand."""
        # A second press already in flight when the first one ended the hand.
        if self.game.finished:
            return
        self.game.hit()
        await self.settle()
        self._refresh_buttons()

    async def apply_stand(self) -> None:
        """Stand, play the dealer out, and settle."""
        if self.game.finished:
            return
        self.game.stand()
        await self.settle()
        self._refresh_buttons()

    async def apply_double(self) -> str | None:
        """Double the stake, take one card, and settle.

        The extra stake is debited before the card is dealt, so a member who
        cannot cover it does not get a free card.

        Returns:
            ``None`` on success, or a message explaining why the hand could not
            be doubled.
        """
        if not self.game.can_double:
            return "You can only double down on your first two cards."

        try:
            marker = await self.db.stake(self.player.id, self.base_bet)
        except InsufficientFundsError as exc:
            return (
                f"Doubling down costs another {embeds.money(self.base_bet)}, "
                f"but your wallet only holds {embeds.money(exc.available)}."
            )
        if marker != self.reset_marker:
            # The hand belongs to the account that was reset, and can no
            # longer pay anything, so the new one must not stake into it.
            await self.db.add_wallet(self.player.id, self.base_bet)
            return "You reset your account after this hand was dealt, so it cannot be doubled."

        # A second press, a Hit, or the timeout can finish the hand while the
        # debit is awaited, which double_down refuses; hand the stake back.
        try:
            self.game.double_down()
        except RuntimeError:
            await self.db.add_wallet(self.player.id, self.base_bet)
            return "You can only double down on your first two cards."
        await self.settle()
        self._refresh_buttons()
        return None

    # -------------------------------------------------------------- events --

    async def on_timeout(self) -> None:
        """Stand automatically so a walked-away hand still pays out."""
        if self.game.finished:
            return
        await self.apply_stand()
        if self.message is not None:
            try:
                await self.message.edit(embed=self.embed(), view=self)
            except discord.HTTPException:
                log.warning("Could not redraw a timed-out blackjack hand", exc_info=True)

    async def _redraw(self, interaction: discord.Interaction) -> None:
        """Replace the message with the current state of the hand."""
        await interaction.response.edit_message(embed=self.embed(), view=self)

    # ------------------------------------------------------------- buttons --

    @discord.ui.button(label="Hit", style=discord.ButtonStyle.primary, custom_id="blackjack:hit")
    async def hit(
        self, interaction: discord.Interaction, _button: discord.ui.Button[BlackjackView]
    ) -> None:
        """Draw another card."""
        await self.apply_hit()
        await self._redraw(interaction)

    @discord.ui.button(
        label="Stand", style=discord.ButtonStyle.secondary, custom_id="blackjack:stand"
    )
    async def stand(
        self, interaction: discord.Interaction, _button: discord.ui.Button[BlackjackView]
    ) -> None:
        """Keep the hand and let the dealer play."""
        await self.apply_stand()
        await self._redraw(interaction)

    @discord.ui.button(
        label="Double Down", style=discord.ButtonStyle.success, custom_id="blackjack:double"
    )
    async def double(
        self, interaction: discord.Interaction, _button: discord.ui.Button[BlackjackView]
    ) -> None:
        """Double the stake and take exactly one more card."""
        problem = await self.apply_double()
        if problem is not None:
            await interaction.response.send_message(
                embed=embeds.error_embed(problem), ephemeral=True
            )
            return
        await self._redraw(interaction)


class CrashView(_PlayerView):
    """A single Cash Out button on a round of crash.

    The round's outcome is always computed from elapsed wall-clock time, via
    the injectable ``now`` callable, rather than from whatever the last
    scheduled redraw happened to show. That is what keeps a throttled or
    skipped tick harmless: cashing out (or busting) is decided by real time,
    the tick is only ever a best-effort cosmetic redraw on top of it.

    Attributes:
        game: The round in play.
        message: The message the button lives on, set by the caller after
            sending so the tick loop and the timeout can redraw it.
    """

    game_key = "crash"

    def __init__(
        self,
        *,
        db: Database,
        game: crash.Game,
        player: discord.abc.User,
        timezone: str,
        rake: float = 0.0,
        creator_tax_rate: float = 0.0,
        creator_tax_user_id: int | None = None,
        reset_marker: float | None = None,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        """Build a view for a freshly dealt round.

        Args:
            db: Open database, used to credit the payout.
            game: The dealt round.
            player: The member who owns the round. Nobody else may press.
            timezone: IANA timezone for the embed timestamp.
            rake: Share of the house's take on this round to send to the
                lottery pot. A round the player wins contributes nothing and
                never pulls the pot back down.
            creator_tax_rate: Share of the house's take on this round to send
                to ``creator_tax_user_id``. Ignored when that user ID is unset.
            creator_tax_user_id: Bank account credited with the creator tax,
                or ``None`` to disable it outright.
            reset_marker: What :meth:`Database.stake` returned for this
                round, so a payout never lands in an account reset since.
            now: Clock used to measure elapsed time, injectable so tests can
                drive a round without real delays.
        """
        super().__init__(timeout=crash.DECISION_TIMEOUT_SECONDS)
        self.db = db
        self.game = game
        self.player = player
        self.timezone = timezone
        self.rake = rake
        self.creator_tax_rate = creator_tax_rate
        self.creator_tax_user_id = creator_tax_user_id
        self.reset_marker = reset_marker
        self.now = now
        self.started_at = self.now()
        self.message: discord.Message | None = None
        self._settled = False
        self._cashed_out_multiplier: float | None = None
        self._refresh_buttons()

    # ----------------------------------------------------------- rendering --

    def elapsed(self) -> float:
        """Seconds since the round started, per the injected clock."""
        return self.now() - self.started_at

    def embed(self) -> discord.Embed:
        """Return the embed for the round as it currently stands."""
        return self._mark(
            embeds.crash_embed(
                self.game,
                self.player,
                self.timezone,
                elapsed=self.elapsed(),
                cashed_out_multiplier=self._cashed_out_multiplier,
            )
        )

    @property
    def cashed_out_multiplier(self) -> float | None:
        """What the player cashed out at, or ``None`` if they have not."""
        return self._cashed_out_multiplier

    def result_line(self) -> str:
        """The embed's Result line, for a page that draws the round itself."""
        if self.voided:
            return embeds.VOIDED_LINE
        return embeds.crash_result_line(
            self.game, elapsed=self.elapsed(), cashed_out_multiplier=self._cashed_out_multiplier
        )

    def _refresh_buttons(self) -> None:
        """Disable the button once the round is settled."""
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = self._settled

    # ------------------------------------------------------------- actions --

    async def settle(self, *, multiplier: float) -> None:
        """Credit the payout once the round is decided.

        Safe to call more than once: only the first call moves money, so a
        cash-out racing a bust tick or a timeout can never pay twice.

        Args:
            multiplier: The multiplier to pay out at, or ``0.0`` for a bust.
        """
        if self._settled:
            return
        self._settled = True

        amount = crash.payout(self.game.stake, multiplier)
        grounded = self.game.crash_point <= 1.0
        await self._pay_out(self.game.stake, amount, false_start=int(grounded))
        self.stop()

    async def apply_cashout(self) -> str | None:
        """Lock in the multiplier at the current elapsed time and settle.

        Returns:
            ``None`` on success, or a message explaining that the round had
            already crashed by the time the press was processed.
        """
        elapsed = self.elapsed()
        if crash.has_crashed(self.game, elapsed):
            return f"Too slow — it already crashed at {self.game.crash_point:.2f}x."

        multiplier = crash.current_multiplier(self.game, elapsed)
        self._cashed_out_multiplier = multiplier
        await self.settle(multiplier=multiplier)
        self._refresh_buttons()
        return None

    async def check_bust(self) -> bool:
        """Settle the round as a bust if it has crashed by now.

        The tick calls this every couple of seconds; the dashboard calls it
        on every poll, so a page watching the round sees the bust the moment
        it happens rather than on the next tick.

        Returns:
            Whether the round busted on this call.
        """
        if self._settled or not crash.has_crashed(self.game, self.elapsed()):
            return False
        await self.settle(multiplier=0.0)
        self._refresh_buttons()
        return True

    def start_ticking(self) -> None:
        """Begin the live redraw loop.

        Call only after :attr:`message` is set, since the first tick may need
        to edit it.
        """
        self._tick.start()

    @tasks.loop(seconds=crash.TICK_SECONDS)
    async def _tick(self) -> None:
        """Redraw the live embed, or settle and stop once the round busts.

        Best-effort: a throttled or failed edit is logged and skipped rather
        than retried or allowed to stop the loop, since the round's outcome
        never depends on whether this redraw lands.
        """
        if self._settled:
            self._tick.stop()
            return

        if await self.check_bust():
            self._tick.stop()

        if self.message is None:
            return
        try:
            await self.message.edit(embed=self.embed(), view=self)
        except discord.HTTPException:
            log.warning("Could not redraw a live crash round", exc_info=True)

    # -------------------------------------------------------------- events --

    async def on_timeout(self) -> None:
        """Force a bust so a walked-away round still settles.

        A safety net only: the tick loop always settles a busted round well
        before this timeout fires, so this only matters if that loop somehow
        stopped running.
        """
        if self._tick.is_running():
            self._tick.stop()
        if self._settled:
            return
        await self.settle(multiplier=0.0)
        self._refresh_buttons()
        if self.message is not None:
            try:
                await self.message.edit(embed=self.embed(), view=self)
            except discord.HTTPException:
                log.warning("Could not redraw a timed-out crash round", exc_info=True)

    async def _redraw(self, interaction: discord.Interaction) -> None:
        """Replace the message with the current state of the round."""
        await interaction.response.edit_message(embed=self.embed(), view=self)

    # ------------------------------------------------------------- buttons --

    @discord.ui.button(
        label="Cash Out", style=discord.ButtonStyle.success, custom_id="crash:cashout"
    )
    async def cash_out(
        self, interaction: discord.Interaction, _button: discord.ui.Button[CrashView]
    ) -> None:
        """Lock in the current multiplier."""
        problem = await self.apply_cashout()
        if problem is not None:
            await interaction.response.send_message(
                embed=embeds.error_embed(problem), ephemeral=True
            )
            return
        await self._redraw(interaction)


class MinesView(_PlayerView):
    """A board of mines tiles, plus a Cash Out button.

    Sixteen tiles in four rows of four, with Cash Out alone on the fifth: the
    layout is Discord's five-rows-of-five component budget used up to its
    edge, which is why the board is sixteen tiles rather than the twenty-five
    the game is usually played on. Twenty-five tiles would fill every row and
    leave nowhere for the button that ends the round.

    Unlike :class:`CrashView` there is no clock in the game, so there is no
    tick loop and no elapsed time to read: the round only moves when the
    player presses something. The view's timeout is therefore the real end of
    an abandoned round rather than a safety net, and it cashes out instead of
    busting -- see :func:`flyconomy.mines.abandoned_multiplier`.

    Attributes:
        game: The round in play.
        message: The message the buttons live on, set by the caller after
            sending so the timeout can redraw it.
    """

    game_key = "mines"

    def __init__(
        self,
        *,
        db: Database,
        game: mines.Game,
        player: discord.abc.User,
        timezone: str,
        rake: float = 0.0,
        creator_tax_rate: float = 0.0,
        creator_tax_user_id: int | None = None,
        reset_marker: float | None = None,
    ) -> None:
        """Build a view for a freshly dealt board.

        Args:
            db: Open database, used to credit the payout.
            game: The dealt round.
            player: The member who owns the round. Nobody else may press.
            timezone: IANA timezone for the embed timestamp.
            rake: Share of the house's take on this round to send to the
                lottery pot. A round the player wins contributes nothing and
                never pulls the pot back down.
            creator_tax_rate: Share of the house's take on this round to send
                to ``creator_tax_user_id``. Ignored when that user ID is unset.
            creator_tax_user_id: Bank account credited with the creator tax,
                or ``None`` to disable it outright.
            reset_marker: What :meth:`Database.stake` returned for this
                round, so a payout never lands in an account reset since.
        """
        super().__init__(timeout=mines.DECISION_TIMEOUT_SECONDS)
        self.db = db
        self.game = game
        self.player = player
        self.timezone = timezone
        self.rake = rake
        self.creator_tax_rate = creator_tax_rate
        self.creator_tax_user_id = creator_tax_user_id
        self.reset_marker = reset_marker
        self.message: discord.Message | None = None
        self._settled = False
        self._cashed_out_multiplier: float | None = None
        for tile in range(mines.TILES):
            self.add_item(_TileButton(tile))
        self._refresh_buttons()

    # ----------------------------------------------------------- rendering --

    def embed(self) -> discord.Embed:
        """Return the embed for the round as it currently stands."""
        return self._mark(
            embeds.mines_embed(
                self.game,
                self.player,
                self.timezone,
                cashed_out_multiplier=self._cashed_out_multiplier,
            )
        )

    @property
    def cashed_out_multiplier(self) -> float | None:
        """What the board was cashed out at, or ``None`` if it was not."""
        return self._cashed_out_multiplier

    def result_line(self) -> str:
        """The embed's Result line: a prompt while live, the outcome once decided."""
        if self.voided:
            return embeds.VOIDED_LINE
        return embeds.mines_result_line(
            self.game, cashed_out_multiplier=self._cashed_out_multiplier
        )

    def _refresh_buttons(self) -> None:
        """Draw the board onto the tiles, and gate the Cash Out button.

        Cashing out is refused until something has been turned over, because
        a round with no presses in it has no multiplier to bank -- walking
        away from one is a refund rather than a result.
        """
        for child in self.children:
            if isinstance(child, _TileButton):
                state = mines.tile_state(self.game, child.tile, finished=self._settled)
                child.label = embeds.mines_label(state)
                child.style = embeds.mines_style(state)
                child.disabled = self._settled or state != mines.HIDDEN
            elif isinstance(child, discord.ui.Button):
                child.disabled = self._settled or not self.game.revealed

    # ------------------------------------------------------------- actions --

    async def settle(self, *, multiplier: float) -> None:
        """Credit the payout once the round is decided.

        Safe to call more than once: only the first call moves money, so a
        press racing the timeout can never pay twice.

        Args:
            multiplier: The multiplier to pay out at, or ``0.0`` for a bust.
        """
        if self._settled:
            return
        self._settled = True

        amount = mines.payout(self.game.stake, multiplier)
        # A busted board counts only its safe tiles as revealed.
        first_tile = not amount and not self.game.revealed
        await self._pay_out(self.game.stake, amount, butterfingers=int(first_tile))
        self.stop()

    async def apply_reveal(self, tile: int) -> str | None:
        """Turn a tile over, settling the round if that decided it.

        A board with nothing left worth pressing -- every safe tile turned
        over, or the multiplier clamped to the cap -- cashes out on the
        player's behalf rather than leaving a button up that can only lose.

        Args:
            tile: The tile pressed, counting left to right and top to bottom.

        Returns:
            ``None`` on success, or a message explaining the refusal.
        """
        if self._settled:
            return "That round is already over."
        if not self.game.can_reveal(tile):
            return "That tile is already turned over."

        if not self.game.reveal(tile):
            await self.settle(multiplier=0.0)
        elif self.game.exhausted:
            self._cashed_out_multiplier = self.game.multiplier
            await self.settle(multiplier=self.game.multiplier)
        self._refresh_buttons()
        return None

    async def apply_cashout(self) -> str | None:
        """Bank the multiplier the board has reached.

        Returns:
            ``None`` on success, or a message explaining the refusal.
        """
        if self._settled:
            return "That round is already over."
        if not self.game.revealed:
            return "Turn over a tile first — there is nothing to cash out yet."

        multiplier = self.game.multiplier
        self._cashed_out_multiplier = multiplier
        await self.settle(multiplier=multiplier)
        self._refresh_buttons()
        return None

    # -------------------------------------------------------------- events --

    async def on_timeout(self) -> None:
        """Settle a walked-away round instead of stranding the stake.

        Cashing out rather than busting, because the player did nothing wrong
        by stopping: every stopping rule meets the same edge, so paying one
        out is not a concession. An untouched board is refunded outright.
        """
        if self._settled:
            return
        multiplier = mines.abandoned_multiplier(self.game)
        self._cashed_out_multiplier = multiplier
        await self.settle(multiplier=multiplier)
        self._refresh_buttons()
        if self.message is not None:
            try:
                await self.message.edit(embed=self.embed(), view=self)
            except discord.HTTPException:
                log.warning("Could not redraw a timed-out mines round", exc_info=True)

    # ------------------------------------------------------------- buttons --

    @discord.ui.button(
        label="Cash Out",
        style=discord.ButtonStyle.success,
        custom_id="mines:cashout",
        row=mines.ROWS,
    )
    async def cash_out(
        self, interaction: discord.Interaction, _button: discord.ui.Button[MinesView]
    ) -> None:
        """Bank what the board has reached."""
        problem = await self.apply_cashout()
        if problem is not None:
            await interaction.response.send_message(
                embed=embeds.error_embed(problem), ephemeral=True
            )
            return
        await interaction.response.edit_message(embed=self.embed(), view=self)


class _TileButton(discord.ui.Button["MinesView"]):
    """One tile of the mines board.

    Four to a row, four rows, leaving the fifth row for Cash Out.
    """

    def __init__(self, tile: int) -> None:
        """Build the button for one tile.

        Args:
            tile: The tile, counting left to right and top to bottom.
        """
        super().__init__(
            label=embeds.mines_label(mines.HIDDEN),
            style=discord.ButtonStyle.secondary,
            custom_id=f"mines:tile:{tile}",
            row=tile // mines.COLUMNS,
        )
        self.tile = tile

    async def callback(self, interaction: discord.Interaction) -> None:
        """Turn this tile over."""
        view = self.view
        assert view is not None  # noqa: S101 - a button always has its view
        problem = await view.apply_reveal(self.tile)
        if problem is not None:
            await interaction.response.send_message(
                embed=embeds.error_embed(problem), ephemeral=True
            )
            return
        await interaction.response.edit_message(embed=view.embed(), view=view)


class JackpotView(discord.ui.View):
    """A Join button on a live, player-funded jackpot round.

    Unlike the blackjack and crash views, this one belongs to everybody: any
    member may press Join, because the game is the other entrants rather than
    the house. The round closes on elapsed wall-clock time read through the
    injectable ``now`` callable, so a throttled or skipped redraw can neither
    extend nor shorten the window in which an ante still counts.

    Attributes:
        state: The round as last read from the database.
        message: The message the button lives on, set by the caller after
            sending so the tick loop and the timeout can redraw it.
    """

    def __init__(
        self,
        *,
        db: Database,
        rng: random.Random,
        state: JackpotState,
        ante: int,
        timezone: str,
        rake: float = 0.0,
        creator_tax_rate: float = 0.0,
        creator_tax_user_id: int | None = None,
        limiter: SlidingWindowLimiter | None = None,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        """Build a view for a round that already holds its opening ante.

        Args:
            db: Open database, used to take antes and pay the pot out.
            rng: Random source for the draw, injectable for deterministic tests.
            state: The round as it stands, already holding the opener's ante.
            ante: The opening ante, which is what the Join button costs. The
                command that opened the round has already checked it against
                the table limit, so a press cannot stake past that limit.
            timezone: IANA timezone for the embed timestamp.
            rake: Share of the house's cut to send to the lottery pot.
            creator_tax_rate: Share of the house's cut to send to
                ``creator_tax_user_id``. Ignored when that user ID is unset.
            creator_tax_user_id: Bank account credited with the creator tax,
                or ``None`` to disable it outright.
            limiter: The shared action budget. A button press does not pass
                through ``BaseCog.cog_check``, so joining spends budget here
                instead; ``None`` disables that, which is what tests want.
            now: Clock used to measure elapsed time, injectable so tests can
                run a round without waiting out its timer.
        """
        super().__init__(timeout=jackpot.DECISION_TIMEOUT_SECONDS)
        self.db = db
        self.rng = rng
        self.state = state
        self.ante = ante
        self.timezone = timezone
        self.rake = rake
        self.creator_tax_rate = creator_tax_rate
        self.creator_tax_user_id = creator_tax_user_id
        self.limiter = limiter
        self.now = now
        self.started_at = self.now()
        self.message: discord.Message | None = None
        self.winner_id: int | None = None
        self.paid = 0
        self.refunded = False
        self._settled = False
        # Holds a join's open check and ante together, and the draw's read and
        # payout together, so an ante can never land between the read the
        # winner is drawn from and the payout that sweeps the pot.
        self._lock = asyncio.Lock()

    # ----------------------------------------------------------- rendering --

    def elapsed(self) -> float:
        """Seconds since the round opened, per the injected clock."""
        return self.now() - self.started_at

    def seconds_left(self) -> float:
        """Seconds until the round stops taking antes, never below zero."""
        return max(0.0, jackpot.ROUND_SECONDS - self.elapsed())

    def is_open(self) -> bool:
        """Whether the round is still taking antes."""
        return not self._settled and self.seconds_left() > 0

    def embed(self) -> discord.Embed:
        """Return the embed for the round as it currently stands."""
        return embeds.jackpot_embed(
            self.state,
            self.timezone,
            ante=self.ante,
            seconds_left=self.seconds_left(),
            winner_id=self.winner_id,
            paid=self.paid,
            refunded=self.refunded,
            finished=self._settled,
        )

    def _refresh_buttons(self) -> None:
        """Disable the button once the round is settled."""
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = self._settled

    # ------------------------------------------------------------- actions --

    async def refresh(self) -> None:
        """Re-read the round, so the embed shows every ante taken so far."""
        self.state = await self.db.jackpot_state()

    async def apply_join(self, user_id: int, amount: int) -> str | None:
        """Ante a member into the round.

        Args:
            user_id: The member joining.
            amount: Dollars to ante. The caller is responsible for checking
                this against the table limit.

        Returns:
            ``None`` on success, or a message explaining the refusal.
        """
        async with self._lock:
            if not self.is_open():
                return "That round has already closed. Start a new one with `jackpot`."

            try:
                entered = await self.db.enter_jackpot(user_id, amount)
            except InsufficientFundsError as exc:
                return (
                    f"An ante of {embeds.money(amount)} is more than your wallet holds "
                    f"({embeds.money(exc.available)})."
                )
            if not entered:
                return "You are already in this round. Everyone antes once."

            await self.refresh()
            return None

    async def settle(self) -> None:
        """Close the round, draw a winner, and pay the pot out.

        Safe to call more than once: only the first call moves money, so the
        closing tick racing the safety-net timeout can never pay twice.

        A round that closes below ``jackpot.MIN_ENTRANTS`` is refunded in full
        rather than drawn, so nobody is charged a cut for a game that had no
        opponent in it.
        """
        if self._settled:
            return
        self._settled = True

        # Wait out a join already past its open check, then read once more
        # before anything moves, so that join is in the draw and the pot both.
        async with self._lock:
            await self.refresh()

            if self.state.entrants < jackpot.MIN_ENTRANTS:
                await self.db.refund_jackpot()
                self.refunded = True
            else:
                cut = jackpot.house_cut(self.state.pot)
                self.winner_id = jackpot.draw_winner(self.state.entries, self.rng)
                self.paid = await self.db.award_jackpot(self.winner_id, cut=cut)

                await split_house_take(
                    self.db,
                    cut,
                    rake=self.rake,
                    creator_tax_rate=self.creator_tax_rate,
                    creator_tax_user_id=self.creator_tax_user_id,
                )

        self._refresh_buttons()
        self.stop()

    def start_ticking(self) -> None:
        """Begin the live redraw loop.

        Call only after :attr:`message` is set, since the first tick may need
        to edit it.
        """
        self._tick.start()

    def cancel(self) -> None:
        """Drop the round without settling it, for a clean shutdown.

        The antes stay in the database, which is exactly where the startup
        refund expects to find a round nobody is left to draw.
        """
        if self._tick.is_running():
            self._tick.cancel()
        self.stop()

    @tasks.loop(seconds=jackpot.TICK_SECONDS)
    async def _tick(self) -> None:
        """Redraw the countdown, or settle and stop once the round closes.

        Best-effort: a throttled or failed edit is logged and skipped rather
        than retried, since when the round closes never depends on whether
        this redraw lands.
        """
        if self._settled:
            self._tick.stop()
            return

        if self.seconds_left() <= 0:
            await self.settle()
            self._tick.stop()
        else:
            await self.refresh()

        if self.message is None:
            return
        try:
            await self.message.edit(embed=self.embed(), view=self)
        except discord.HTTPException:
            log.warning("Could not redraw a live jackpot round", exc_info=True)

    # -------------------------------------------------------------- events --

    async def on_timeout(self) -> None:
        """Draw the round so a stalled tick loop still pays the pot out.

        A safety net only: the tick loop settles a closed round well before
        this fires, so this only matters if that loop stopped running. Leaving
        it unsettled would strand every ante in the database until a restart
        refunded them.
        """
        if self._tick.is_running():
            self._tick.stop()
        if self._settled:
            return
        await self.settle()
        await self.redraw()

    async def redraw(self) -> None:
        """Edit the round's message in place, best effort."""
        if self.message is None:
            return
        try:
            await self.message.edit(embed=self.embed(), view=self)
        except discord.HTTPException:
            log.warning("Could not redraw a jackpot round", exc_info=True)

    def _spend_budget(self, user_id: int) -> str | None:
        """Charge a button press against the shared action budget.

        A press never passes through ``BaseCog.cog_check``, so without this a
        member could join every round on the server as fast as they can click.

        Args:
            user_id: The member pressing.

        Returns:
            ``None`` when the press is allowed, or a message telling them how
            long to wait.
        """
        if self.limiter is None:
            return None
        wait = self.limiter.acquire(user_id)
        if wait:
            return f"You are acting too quickly. Try again in {max(1, round(wait))} seconds."
        return None

    # ------------------------------------------------------------- buttons --

    @discord.ui.button(label="Join", style=discord.ButtonStyle.success, custom_id="jackpot:join")
    async def join(
        self, interaction: discord.Interaction, _button: discord.ui.Button[JackpotView]
    ) -> None:
        """Ante the round's opening amount into the pot."""
        problem = self._spend_budget(interaction.user.id)
        if problem is None:
            problem = await self.apply_join(interaction.user.id, self.ante)
        if problem is not None:
            await interaction.response.send_message(
                embed=embeds.error_embed(problem), ephemeral=True
            )
            return
        await interaction.response.edit_message(embed=self.embed(), view=self)


class MatchView(discord.ui.View):
    """Shared behaviour for a head-to-head match whose stakes are in escrow.

    Both stakes are held before a match view exists, so settling is a matter of
    releasing that hold: to the winner less the house's cut, or back to both
    when nobody won. Every way a match can end routes through :meth:`settle`,
    which moves money exactly once, and the two ways a match can *stop
    existing* are covered elsewhere -- ``Gambling.cog_load`` refunds every hold
    at startup, and ``Database.purge_user`` voids a match and refunds the
    opponent. A new game that holds money across turns needs all four paths.

    A match's timeout is per move rather than per match, because discord.py
    restarts it on every interaction. A player who walks away therefore
    forfeits instead of leaving two stakes held indefinitely.

    Attributes:
        players: Both players, the one to move first at index zero.
        message: The message the match lives on, set by the caller after
            sending so the timeout can redraw it.
    """

    def __init__(
        self,
        *,
        db: Database,
        players: tuple[discord.abc.User, discord.abc.User],
        hold_id: int,
        bet: int,
        timezone: str,
        timeout: float,
        rake: float = 0.0,
        creator_tax_rate: float = 0.0,
        creator_tax_user_id: int | None = None,
    ) -> None:
        """Bind a match to the stakes already held for it.

        Args:
            db: Open database, used to release the escrowed stakes.
            players: Both players, the one to move first at index zero.
            hold_id: The escrow holding both stakes.
            bet: What each player staked.
            timezone: IANA timezone for the embed timestamp.
            timeout: Seconds a player has to move before forfeiting.
            rake: Share of the house's cut to send to the lottery pot.
            creator_tax_rate: Share of the house's cut to send to
                ``creator_tax_user_id``. Ignored when that user ID is unset.
            creator_tax_user_id: Bank account credited with the creator tax,
                or ``None`` to disable it outright.
        """
        super().__init__(timeout=timeout)
        self.db = db
        self.players = players
        self.hold_id = hold_id
        self.bet = bet
        self.timezone = timezone
        self.rake = rake
        self.creator_tax_rate = creator_tax_rate
        self.creator_tax_user_id = creator_tax_user_id
        self.message: discord.Message | None = None
        self.winner: discord.abc.User | None = None
        self.forfeited = False
        self.voided = False
        self.drawn = False
        self.paid = 0
        self._settled = False

    # ------------------------------------------------------ for subclasses --

    @property
    def to_move(self) -> discord.abc.User:
        """The player whose turn it is."""
        raise NotImplementedError

    def house_cut(self, pot: int) -> int:
        """Return what the house keeps from this game's pot."""
        raise NotImplementedError

    def embed(self) -> discord.Embed:
        """Return the embed for the match as it currently stands."""
        raise NotImplementedError

    def _refresh_buttons(self) -> None:
        """Match the buttons to the position."""
        raise NotImplementedError

    # ----------------------------------------------------------- rendering --

    @property
    def settled(self) -> bool:
        """Whether the stakes have been released."""
        return self._settled

    def is_player(self, user_id: int) -> bool:
        """Return whether a member is in this match."""
        return any(player.id == user_id for player in self.players)

    def opponent_of(self, user: discord.abc.User) -> discord.abc.User:
        """Return the other player.

        Args:
            user: One of the two players.

        Returns:
            The other one.
        """
        first, second = self.players
        return second if user.id == first.id else first

    # ------------------------------------------------------------- actions --

    async def apply_resign(self, user_id: int) -> str | None:
        """Concede the match, handing the pot to the other player.

        Args:
            user_id: The member resigning.

        Returns:
            ``None`` on success, or a message explaining the refusal.
        """
        if self._settled:
            return "That match is already over."
        resigning = next(player for player in self.players if player.id == user_id)
        await self.settle(forfeited_by=resigning)
        return None

    async def settle(
        self,
        *,
        winner: discord.abc.User | None = None,
        forfeited_by: discord.abc.User | None = None,
    ) -> None:
        """Release the escrowed stakes, once.

        Safe to call more than once: only the first call moves money, so a
        resignation racing the move timeout can never pay out twice.

        Args:
            winner: The player who won on the board, if one did.
            forfeited_by: The player who resigned or ran out of time, if the
                match ended that way instead.
        """
        if self._settled:
            return
        self._settled = True

        if forfeited_by is not None:
            self.forfeited = True
            winner = self.opponent_of(forfeited_by)
        self.winner = winner

        if winner is None:
            # Nobody won: both stakes go back untouched, the same as a push at
            # blackjack or a tie at war.
            returned = await self.db.refund_escrow(self.hold_id)
            self.voided = returned == 0
            self.drawn = not self.voided
        else:
            cut = self.house_cut(self.bet * 2)
            self.paid = await self.db.settle_escrow(self.hold_id, winner_id=winner.id, cut=cut)
            if self.paid == 0:
                # The hold was gone, so a purge voided this match while it was
                # being played and both stakes have already gone back.
                self.voided = True
                self.winner = None
                self.forfeited = False
            else:
                await split_house_take(
                    self.db,
                    cut,
                    rake=self.rake,
                    creator_tax_rate=self.creator_tax_rate,
                    creator_tax_user_id=self.creator_tax_user_id,
                )

        self._refresh_buttons()
        self.stop()

    # -------------------------------------------------------------- events --

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        """Let only the two players press anything.

        Whose turn it is is checked in the callback instead, so that a player
        can always resign, including on their opponent's turn.

        Args:
            interaction: The button press.

        Returns:
            Whether the press should be handled.
        """
        if self.is_player(interaction.user.id):
            return True
        await interaction.response.send_message(
            embed=embeds.error_embed("That is not your match."), ephemeral=True
        )
        return False

    async def on_timeout(self) -> None:
        """Forfeit for whoever was to move, so a walked-away match still pays.

        Without this the two stakes would sit in escrow until the next
        restart, which is the one thing a held wager must never do.
        """
        if self._settled:
            return
        await self.settle(forfeited_by=self.to_move)
        await self.redraw()

    async def redraw(self) -> None:
        """Edit the match's message in place, best effort."""
        if self.message is None:
            return
        try:
            await self.message.edit(embed=self.embed(), view=self)
        except discord.HTTPException:
            log.warning("Could not redraw a match", exc_info=True)


class TicTacToeView(MatchView):
    """A best-of-three tic-tac-toe match, played on the buttons themselves.

    The nine cells are nine buttons in three rows of three, so the grid the
    players press is the board: there is no picture of it in the embed to keep
    in step, and a finished match leaves the position on screen in its disabled
    buttons.

    A drawn board is replayed with the seats swapped rather than settled, for
    the reason set out in :mod:`flyconomy.tictactoe`: two players paying
    attention draw every time, and a match that refunded on the first draw
    would almost never move any money. Only after
    ``tictactoe.BOARDS_PER_MATCH`` drawn boards is the match called off and
    both stakes returned.

    Attributes:
        game: The board being played now.
        board_number: Which board of the match that is, counting from one.
    """

    def __init__(self, *, game: tictactoe.Game, **kwargs: object) -> None:
        """Build a view for a match whose stakes are already held.

        Args:
            game: The first board, usually empty.
            **kwargs: Passed through to :class:`MatchView`.
        """
        super().__init__(timeout=tictactoe.MOVE_TIMEOUT_SECONDS, **kwargs)  # type: ignore[arg-type]
        self.game = game
        self.board_number = 1
        for index in range(tictactoe.CELLS):
            self.add_item(_CellButton(index))
        self._refresh_buttons()

    # ----------------------------------------------------------- rendering --

    @property
    def to_move(self) -> discord.abc.User:
        """The player whose turn it is."""
        return self.players[self.game.turn - 1]

    def house_cut(self, pot: int) -> int:
        """Return what the house keeps from a decided match."""
        return tictactoe.house_cut(pot)

    def embed(self) -> discord.Embed:
        """Return the embed for the match as it currently stands."""
        return embeds.tictactoe_embed(
            self.players,
            self.timezone,
            bet=self.bet,
            board_number=self.board_number,
            to_move=None if self.settled else self.to_move,
            winner=self.winner,
            forfeited=self.forfeited,
            voided=self.voided,
            drawn=self.drawn,
            paid=self.paid,
        )

    def _refresh_buttons(self) -> None:
        """Draw the position onto the buttons: a taken cell cannot be played."""
        winning = set(self.game.winning_cells)
        for child in self.children:
            if isinstance(child, _CellButton):
                mark = self.game.cell(child.index)
                child.label = embeds.tictactoe_label(mark)
                child.style = embeds.tictactoe_style(mark, won=child.index in winning)
                child.disabled = self.settled or mark != tictactoe.EMPTY
            elif isinstance(child, discord.ui.Button):
                child.disabled = self.settled

    # ------------------------------------------------------------- actions --

    async def apply_place(self, user_id: int, index: int) -> str | None:
        """Play the moving player's mark, and take the board to its end.

        Args:
            user_id: The member pressing.
            index: Cell to play, counting left to right and top to bottom.

        Returns:
            ``None`` on success, or a message explaining the refusal.
        """
        if self.settled:
            return "That match is already over."
        if user_id != self.to_move.id:
            return f"It is {self.to_move.display_name}'s turn."
        if not self.game.can_place(index):
            return "That square is taken."

        self.game.place(index)
        if self.game.finished:
            await self._finish_board()
        self._refresh_buttons()
        return None

    async def _finish_board(self) -> None:
        """Settle a won board, or deal the next one after a drawn board.

        The seats swap between boards. Moving first is the whole of the
        advantage at tic-tac-toe, so handing it to the same player every board
        would decide the match before it started.
        """
        if self.game.winner is not None:
            await self.settle(winner=self.players[self.game.winner - 1])
            return

        if self.board_number >= tictactoe.BOARDS_PER_MATCH:
            await self.settle()
            return

        self.board_number += 1
        self.players = (self.players[1], self.players[0])
        self.game = tictactoe.Game.new()

    # ------------------------------------------------------------- buttons --

    @discord.ui.button(
        label="Resign", style=discord.ButtonStyle.danger, custom_id="tictactoe:resign", row=3
    )
    async def resign(
        self, interaction: discord.Interaction, _button: discord.ui.Button[TicTacToeView]
    ) -> None:
        """Concede the match."""
        problem = await self.apply_resign(interaction.user.id)
        if problem is not None:
            await interaction.response.send_message(
                embed=embeds.error_embed(problem), ephemeral=True
            )
            return
        await interaction.response.edit_message(embed=self.embed(), view=self)


class _CellButton(discord.ui.Button["TicTacToeView"]):
    """One square of the tic-tac-toe grid.

    Three of these to a row, three rows, which is Discord's five-per-row limit
    used as the layout rather than fought with: the wrap is the grid.
    """

    def __init__(self, index: int) -> None:
        """Build the button for one square.

        Args:
            index: Cell to play, counting left to right and top to bottom.
        """
        super().__init__(
            label=embeds.tictactoe_label(tictactoe.EMPTY),
            style=discord.ButtonStyle.secondary,
            custom_id=f"tictactoe:cell:{index}",
            row=index // tictactoe.SIZE,
        )
        self.index = index

    async def callback(self, interaction: discord.Interaction) -> None:
        """Play the pressing player's mark in this square."""
        view = self.view
        assert view is not None  # noqa: S101 - a button always has its view
        problem = await view.apply_place(interaction.user.id, self.index)
        if problem is not None:
            await interaction.response.send_message(
                embed=embeds.error_embed(problem), ephemeral=True
            )
            return
        await interaction.response.edit_message(embed=view.embed(), view=view)


class MatchChallengeView(discord.ui.View):
    """Accept and decline buttons on a challenge to a head-to-head match.

    A challenge is either aimed at one member or left open for whoever takes it
    first. Nothing is staked while this view is up: both stakes are taken in
    one transaction the moment it is accepted, and the match replaces this view
    on the same message. A challenge that lapses or is turned down therefore
    has nothing to refund.

    An open challenge can be pressed by several members at once, so accepting
    is serialized behind a lock. Without it two presses could both get past the
    "still open" check while the first was still awaiting its escrow, and the
    challenger would be staked twice for one seat.

    Attributes:
        challenged: The member the challenge names, or ``None`` when anyone may
            take it.
        accepter: Whoever took it, once somebody has.
        message: The message the buttons live on, set by the caller after
            sending so the timeout can redraw it.
        match: The match's view, once the challenge has been accepted.
    """

    def __init__(
        self,
        *,
        db: Database,
        rng: random.Random,
        game_name: str,
        title: str,
        payout: Callable[[int], int],
        build_match: Callable[[int, tuple[discord.abc.User, discord.abc.User]], MatchView],
        challenger: discord.abc.User,
        challenged: discord.abc.User | None = None,
        bet: int,
        timezone: str,
        timeout: float,
        limiter: SlidingWindowLimiter | None = None,
    ) -> None:
        """Build a view offering a match.

        Args:
            db: Open database, used to take both stakes on acceptance.
            rng: Random source, used to decide who moves first.
            game_name: Which game this is, recorded against the escrow.
            title: What to call the game in the embed.
            payout: This game's payout for a given pot, used to show what the
                winner stands to take.
            build_match: Builds the match view from the escrow's id and the
                seated players. It closes over the stake and the payout
                settings, so this view never needs to know them.
            challenger: The member who called the match.
            challenged: The member being challenged, or ``None`` to leave the
                offer open to anyone.
            bet: Dollars each player stakes. The caller has already checked it
                against the table limit.
            timezone: IANA timezone for the embed timestamp.
            timeout: Seconds before an unanswered challenge lapses.
            limiter: The shared action budget. Accepting is a wager that never
                passes through ``BaseCog.cog_check``, so it spends budget here
                instead; ``None`` disables that, which is what tests want.
        """
        super().__init__(timeout=timeout)
        self.db = db
        self.rng = rng
        self.game_name = game_name
        self.title = title
        self.payout = payout
        self.build_match = build_match
        self.challenger = challenger
        self.challenged = challenged
        self.bet = bet
        self.timezone = timezone
        self.limiter = limiter
        self.message: discord.Message | None = None
        self.match: MatchView | None = None
        self.accepter: discord.abc.User | None = None
        self.declined_by: discord.abc.User | None = None
        self._answered = False
        self._lock = asyncio.Lock()

    # ----------------------------------------------------------- rendering --

    @property
    def is_open(self) -> bool:
        """Whether anyone may take the challenge, rather than one named member."""
        return self.challenged is None

    def _describe(self) -> str:
        """Name the challenge, for the messages that report how it ended."""
        if self.challenged is None:
            return f"{self.challenger.mention}'s open challenge for {embeds.money(self.bet)}"
        return f"{self.challenger.mention}'s challenge to {self.challenged.mention}"

    def embed(self) -> discord.Embed:
        """Return the embed for the challenge as it currently stands."""
        if self.declined_by is not None:
            who = "withdrawn" if self.declined_by.id == self.challenger.id else "declined"
            return embeds.error_embed(f"{self._describe()} was {who}. Nothing was staked.")
        if self._answered and self.match is None:
            return embeds.error_embed(f"{self._describe()} lapsed. Nothing was staked.")
        return embeds.match_challenge_embed(
            self.title,
            self.challenger,
            self.challenged,
            self.bet,
            self.timezone,
            winner_takes=self.payout(self.bet * 2),
            lapses_in=self.timeout or 0,
        )

    # ------------------------------------------------------------- actions --

    def may_accept(self, accepter: discord.abc.User) -> str | None:
        """Return why a member cannot take this challenge, if they cannot.

        Args:
            accepter: The member trying to take it.

        Returns:
            ``None`` when they may, or a message explaining why not.
        """
        if accepter.id == self.challenger.id:
            return "You cannot accept your own challenge."
        challenged = self.challenged
        if challenged is not None and accepter.id != challenged.id:
            return f"That challenge is for {challenged.display_name}."
        return None

    async def apply_accept(self, accepter: discord.abc.User) -> str | None:
        """Take both stakes and start the match.

        Args:
            accepter: The member taking the challenge.

        Returns:
            ``None`` on success, or a message explaining why the match could
            not start. Neither stake is taken in that case.
        """
        problem = self.may_accept(accepter)
        if problem is not None:
            return problem

        async with self._lock:
            if self._answered:
                return "That challenge is no longer open."
            try:
                hold = await self.db.open_escrow(
                    self.game_name, self.challenger.id, accepter.id, self.bet
                )
            except InsufficientFundsError:
                return await self._describe_shortfall(accepter)
            self._answered = True
            self.accepter = accepter

        self.match = self.build_match(hold.hold_id, self._seat(accepter))
        self.stop()
        return None

    def apply_decline(self, user: discord.abc.User) -> str | None:
        """Close the challenge without staking anything.

        An open challenge is nobody's to turn down but the member who made it,
        so only they can withdraw one. A named challenge can be closed by
        either side.

        Args:
            user: Whoever is turning it down.

        Returns:
            ``None`` on success, or a message explaining the refusal.
        """
        if self._answered:
            return "That challenge is no longer open."
        if self._lock.locked():
            # An accept is staking both sides right now; withdrawing under it
            # would report "nothing was staked" for a match about to start.
            return "Someone is accepting that challenge right now."
        if user.id != self.challenger.id and (
            self.challenged is None or user.id != self.challenged.id
        ):
            return "Only the member who opened that challenge can withdraw it."

        self._answered = True
        self.declined_by = user
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True
        self.stop()
        return None

    def _seat(self, accepter: discord.abc.User) -> tuple[discord.abc.User, discord.abc.User]:
        """Decide who moves first.

        Moving first is a real advantage in both of these games, so it is drawn
        rather than handed to whoever typed the command.
        """
        seated = [self.challenger, accepter]
        self.rng.shuffle(seated)
        return seated[0], seated[1]

    async def _describe_shortfall(self, accepter: discord.abc.User) -> str:
        """Name whichever player can no longer cover the stake."""
        for player in (self.challenger, accepter):
            account = await self.db.get_account(player.id)
            if account.wallet < self.bet:
                return (
                    f"{player.display_name} cannot cover {embeds.money(self.bet)} "
                    f"right now. Neither stake was taken."
                )
        return "One of you cannot cover the stake. Neither stake was taken."

    def _spend_budget(self, user_id: int) -> str | None:
        """Charge accepting against the shared action budget.

        Args:
            user_id: The member accepting.

        Returns:
            ``None`` when the press is allowed, or a message telling them how
            long to wait.
        """
        if self.limiter is None:
            return None
        wait = self.limiter.acquire(user_id)
        if wait:
            return f"You are acting too quickly. Try again in {max(1, round(wait))} seconds."
        return None

    # -------------------------------------------------------------- events --

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        """Let anyone press an open challenge, and only the two named answer one.

        An open challenge has to reach every member who might take it, so the
        rules about who may accept and who may withdraw are enforced in the
        callbacks instead.

        Args:
            interaction: The button press.

        Returns:
            Whether the press should be handled.
        """
        challenged = self.challenged
        if challenged is None or interaction.user.id in (self.challenger.id, challenged.id):
            return True
        await interaction.response.send_message(
            embed=embeds.error_embed("That challenge is not yours to answer."), ephemeral=True
        )
        return False

    async def on_timeout(self) -> None:
        """Withdraw the challenge once it has gone unanswered for long enough.

        Nothing was staked, so nothing goes back; this only takes the live
        button off a stale offer. An accept still staking when the timer runs
        out is waited for, so a match it starts is not drawn over as lapsed.
        """
        async with self._lock:
            if self._answered:
                return
            self._answered = True
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(embed=self.embed(), view=self)
            except discord.HTTPException:
                log.warning("Could not redraw a lapsed challenge", exc_info=True)

    # ------------------------------------------------------------- buttons --

    @discord.ui.button(label="Accept", style=discord.ButtonStyle.success, custom_id="match:accept")
    async def accept(
        self, interaction: discord.Interaction, _button: discord.ui.Button[MatchChallengeView]
    ) -> None:
        """Take both stakes and put the match up in place of the challenge."""
        problem = self.may_accept(interaction.user)
        if problem is None:
            problem = self._spend_budget(interaction.user.id)
        if problem is None:
            problem = await self.apply_accept(interaction.user)
        if problem is not None:
            await interaction.response.send_message(
                embed=embeds.error_embed(problem), ephemeral=True
            )
            return

        assert self.match is not None  # noqa: S101 - set by a successful accept
        try:
            await interaction.response.edit_message(embed=self.match.embed(), view=self.match)
        except discord.HTTPException:
            # The board never reached anyone, and a match view only times out
            # once it is posted, so call it off rather than hold both stakes.
            await self.match.settle()
            raise
        self.match.message = self.message

    @discord.ui.button(
        label="Decline", style=discord.ButtonStyle.secondary, custom_id="match:decline"
    )
    async def decline(
        self, interaction: discord.Interaction, _button: discord.ui.Button[MatchChallengeView]
    ) -> None:
        """Turn the challenge down, or withdraw it."""
        problem = self.apply_decline(interaction.user)
        if problem is not None:
            await interaction.response.send_message(
                embed=embeds.error_embed(problem), ephemeral=True
            )
            return
        await interaction.response.edit_message(embed=self.embed(), view=self)


class SupplyDropView(discord.ui.View):
    """A supply drop: one button, and the first member to press it keeps the cash.

    Presses can arrive together, and the drop can time out while one is being
    paid, so grabbing and expiring share a lock: exactly one of them wins, and
    the cash is paid at most once.
    """

    def __init__(self, *, db: Database, amount: int, timezone: str) -> None:
        """Hold ``amount`` until someone grabs it or :data:`events.DROP_TIMEOUT_SECONDS` pass."""
        super().__init__(timeout=events.DROP_TIMEOUT_SECONDS)
        self.db = db
        self.amount = amount
        self.timezone = timezone
        self.winner: discord.abc.User | None = None
        self.expired = False
        self.message: discord.Message | None = None
        self._lock = asyncio.Lock()

    def embed(self) -> discord.Embed:
        """Draw the drop as it stands."""
        return embeds.drop_embed(
            self.amount, self.winner, expired=self.expired, timezone=self.timezone
        )

    async def apply_grab(self, user: discord.abc.User) -> bool:
        """Pay the drop to ``user`` if nobody has it yet.

        Returns:
            Whether they got it.
        """
        async with self._lock:
            if self.winner is not None or self.expired:
                return False
            await self.db.grab_drop(user.id, self.amount)
            self.winner = user
        self.clear_items()
        self.stop()
        return True

    async def on_timeout(self) -> None:
        """Take the drop away, unless a grab got there first."""
        async with self._lock:
            if self.winner is not None:
                return
            self.expired = True
        self.clear_items()
        if self.message is not None:
            try:
                await self.message.edit(embed=self.embed(), view=None)
            except discord.HTTPException:
                log.warning("Could not mark supply drop %s as gone", self.message.id)

    @discord.ui.button(label="Grab it", emoji="📦", style=discord.ButtonStyle.success)
    async def grab(
        self, interaction: discord.Interaction, _button: discord.ui.Button[SupplyDropView]
    ) -> None:
        """Try to grab the drop."""
        if not await self.apply_grab(interaction.user):
            await interaction.response.send_message(
                embed=embeds.error_embed("Someone beat you to it."), ephemeral=True
            )
            return
        await interaction.response.edit_message(embed=self.embed(), view=None)
        if interaction.channel is not None:
            await announce_achievements(self.db, interaction.user, interaction.channel)  # type: ignore[arg-type]
