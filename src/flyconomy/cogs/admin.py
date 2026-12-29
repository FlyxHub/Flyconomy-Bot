"""Owner-only maintenance commands.

These stay classic prefix commands rather than slash commands. A slash command
is published to every member's command picker, so an owner-only slash command
advertises itself to people who can never run it.
"""

from __future__ import annotations

import asyncio
import datetime
import logging
import random
import re
from typing import Final
from zoneinfo import ZoneInfo

import discord
from discord.ext import commands, tasks

from flyconomy import economy, embeds, events
from flyconomy.bot import FlyconomyBot
from flyconomy.cogs.base import BaseCog
from flyconomy.cogs.events import Events
from flyconomy.database import Database

log = logging.getLogger(__name__)

#: A raw snowflake or a mention of one. Deliberately looser than discord.py's
#: own mention converters, which require a plausible 15-20 digit snowflake: the
#: rows worth purging by hand are the impossible ones, such as user 1, that no
#: real member could ever own and that no member converter will resolve.
_USER_REFERENCE = re.compile(r"<@!?(\d+)>|(\d+)")

#: Where a close nobody typed reports to: the owner's DMs, since there is no
#: channel it was asked for in. No Discord channel has this id.
OWNER_DM: Final = 0


def _parse_user(user: str) -> int:
    """Read a user id from a bare snowflake or a mention of one.

    Args:
        user: The command argument.

    Returns:
        The id. It is not looked up, so it may belong to nobody.

    Raises:
        commands.BadArgument: If the argument holds no id.
    """
    match = _USER_REFERENCE.fullmatch(user.strip())
    if match is None:
        raise commands.BadArgument(f"{user!r} is not a user id or a mention.")
    return int(match.group(1) or match.group(2))


class Admin(BaseCog, name="Admin"):
    """Commands restricted to the bot owner."""

    async def cog_check(self, ctx: commands.Context[FlyconomyBot]) -> bool:  # type: ignore[override]
        """Restrict every command in this cog to the bot owner.

        Args:
            ctx: Invocation context.

        Returns:
            ``True`` if the caller owns the bot.

        Raises:
            commands.NotOwner: If the caller is not the owner.
        """
        if not await self.bot.is_owner(ctx.author):
            raise commands.NotOwner
        return True

    async def cog_load(self) -> None:
        """Start the timer that ends the season at New Year."""
        # Read now, because on_ready clears it once it has been reported.
        self._just_tried = self.bot.season_close is not None
        # A second past, so a timer that fires a moment early is still in January.
        midnight = datetime.time(0, 0, 1, tzinfo=ZoneInfo(self.timezone))
        self.season_loop.change_interval(time=midnight)
        self.season_loop.start()

    async def cog_unload(self) -> None:
        """Stop the timer when the extension is unloaded."""
        self.season_loop.cancel()

    @commands.command(name="adminme")
    async def adminme(self, ctx: commands.Context[FlyconomyBot]) -> None:
        """Give yourself the admin miner, which always mines the maximum yield."""
        await self.db.set_miner_level(ctx.author.id, economy.ADMIN_MINER_LEVEL)
        await ctx.send(f"Miner set to level {economy.ADMIN_MINER_LEVEL}.")

    @commands.command(name="adminmine")
    async def adminmine(self, ctx: commands.Context[FlyconomyBot], amount: int) -> None:
        """Mint Flyxcoin into your own account.

        Args:
            ctx: Invocation context.
            amount: Coins to add. A negative amount removes them.
        """
        await self.db.add_crypto(ctx.author.id, amount)
        await ctx.send(f"Adjusted your Flyxcoin by {amount:,}.")

    @commands.command(name="adjust")
    async def adjust(
        self, ctx: commands.Context[FlyconomyBot], user: str, balance: str, amount: int
    ) -> None:
        """Add to or remove from a member's wallet, bank, or Flyxcoin.

        Takes the id rather than a member, like ``purge``, so an account can be
        corrected after its owner has left. An unknown id is refused rather than
        adjusted, since a mistyped id would otherwise found a new account.

        Args:
            ctx: Invocation context.
            user: A user id, or a mention of one.
            balance: ``wallet``, ``bank``, or ``flx``.
            amount: The change. A negative amount removes, and is refused if it
                would take the balance below zero.

        Raises:
            commands.BadArgument: If ``user`` holds no id or ``balance`` is unknown.
        """
        user_id = _parse_user(user)
        adders = {
            "wallet": self.db.add_wallet,
            "bank": self.db.add_bank,
            "flx": self.db.add_crypto,
        }
        key = balance.lower()
        if key not in adders:
            raise commands.BadArgument(
                f"{balance!r} is not a balance. Use `wallet`, `bank`, or `flx`."
            )
        if await self.db.find_account(user_id) is None:
            await ctx.send(f"`{user_id}` is not in the database.")
            return

        await adders[key](user_id, amount)

        account = await self.db.get_account(user_id)
        now = {
            "wallet": embeds.money(account.wallet),
            "bank": embeds.money(account.bank),
            "flx": f"{account.crypto:,} FLX",
        }[key]
        await ctx.send(f"Adjusted `{user_id}`'s {key} by {amount:+,}. It is now {now}.")

    @commands.command(name="startevent")
    async def start_event(self, ctx: commands.Context[FlyconomyBot], name: str) -> None:
        """Start a server event now: goldrush, charity, crimewave, or drop.

        It is announced where the scheduler would announce it, or here when no
        announcement channel is set. A timed event replaces any running one.

        Args:
            ctx: Invocation context.
            name: Which event.
        """
        event = events.BY_KEY.get(name.lower())
        cog = self.bot.get_cog("Events")
        if event is None or not isinstance(cog, Events):
            await ctx.send(f"Unknown event. Try one of: {', '.join(events.BY_KEY)}.")
            return
        if await cog.start_announced(event):
            await ctx.send(f"Started {event.emoji} {event.name}.")
        else:
            await cog.start(event, ctx)

    @commands.command(name="reset")
    async def reset(self, ctx: commands.Context[FlyconomyBot], member: discord.Member) -> None:
        """Delete a member's account, which resets them to a new player.

        Args:
            ctx: Invocation context.
            member: The member to reset.
        """
        deleted = await self.db.delete_account(member.id)
        if deleted:
            await ctx.send(f"Reset {member.mention}.")
        else:
            await ctx.send(f"{member.mention} does not have an account.")

    @commands.command(name="purge")
    async def purge(self, ctx: commands.Context[FlyconomyBot], user: str) -> None:
        """Delete a user id from every table, by id rather than by member.

        ``reset`` takes a real member, so it cannot touch a row belonging to an
        id that no longer resolves to anyone — a bogus id from an old bug, or a
        member Discord no longer knows about. This takes the id itself, either
        bare or as a mention, and never looks it up.

        Args:
            ctx: Invocation context.
            user: A user id, or a mention of one.

        Raises:
            commands.BadArgument: If the argument holds no id.
        """
        user_id = _parse_user(user)

        result = await self.db.purge_user(user_id)
        if not result.found:
            await ctx.send(f"`{user_id}` is not in the database.")
            return

        removed = []
        if result.account:
            removed.append("their account")
        if result.lottery_entries == 1:
            removed.append("1 lottery entry")
        elif result.lottery_entries:
            removed.append(f"{result.lottery_entries} lottery entries")
        if result.jackpot_entries == 1:
            removed.append("1 jackpot ante")
        elif result.jackpot_entries:
            removed.append(f"{result.jackpot_entries} jackpot antes")
        if result.escrow_holds == 1:
            removed.append("1 live match, refunding their opponent")
        elif result.escrow_holds:
            removed.append(f"{result.escrow_holds} live matches, refunding their opponents")
        await ctx.send(f"Purged `{user_id}`, removing {' and '.join(removed)}.")

    @commands.command(name="sync")
    async def sync(self, ctx: commands.Context[FlyconomyBot]) -> None:
        """Republish slash commands to Discord.

        Run this after adding or renaming a command. A global sync can take up
        to an hour to reach every client.
        """
        async with ctx.typing():
            count = await self.bot.sync_commands()
        scope = (
            f"guild {self.settings.dev_guild_id}"
            if self.settings.dev_guild_id is not None
            else "globally"
        )
        await ctx.send(f"Synced {count} slash commands {scope}.")

    @commands.command(name="draw")
    async def draw(self, ctx: commands.Context[FlyconomyBot]) -> None:
        """Run a lottery draw now, instead of waiting for the schedule."""
        cog = self.bot.get_cog("Lottery")
        if cog is None:  # pragma: no cover - the extension is always loaded
            await ctx.send("The lottery is not loaded.")
            return

        winner, amount = await cog.run_draw()  # type: ignore[attr-defined]
        if winner is None:
            await ctx.send(f"Nobody entered, so the pot rolls over at {embeds.money(amount)}.")
            return
        await ctx.send(f"<@{winner}> won {embeds.money(amount)}!")

    @commands.command(name="closeseason")
    async def close_season(
        self, ctx: commands.Context[FlyconomyBot], season: int | None = None
    ) -> None:
        """End the season: archive the standings, wipe the economy, start fresh.

        Bare, this only says what would happen. Naming the season is the
        confirmation. The bot then runs a last lottery draw and restarts, and
        the wipe happens as it starts up, when nothing can be in play -- see
        :meth:`Database.close_season`.

        Args:
            ctx: Invocation context.
            season: The year being closed, to confirm it.

        Raises:
            commands.BadArgument: If ``season`` is not the one that would close.
        """
        closing = economy.closing_season(self.today())
        if season is not None and season != closing:
            raise commands.BadArgument(f"the season to close is {closing}, not {season}")
        if await self.db.season_requested(closing):
            await ctx.send(f"Season {closing} is already closed.")
            return

        if season is None:
            accounts = len(await self.db.net_worths(economy.FLX_PRICE))
            lottery = await self.db.lottery_state()
            pot = (
                f"draws the {embeds.money(lottery.pot)} lottery pot"
                if lottery.entrants
                else f"destroys the {embeds.money(lottery.pot)} lottery pot, since nobody is in it"
            )
            await ctx.send(
                f"**Closing season {closing}** {pot}, hands back every open bet, tournament fee, "
                f"and bounty, archives the final standings of {accounts:,} accounts, and then "
                "wipes every balance, coin, miner, and security level. Achievements and career "
                "stats stay. The bot restarts to do it, and backs up the database first.\n"
                f"To go ahead, send `{self.settings.command_prefix}closeseason {closing}`."
            )
            return

        if not await self._request_close(closing, ctx.channel.id):
            await ctx.send(f"Season {closing} is already closed.")
            return
        await ctx.send(
            f"Closing season {closing}. I am restarting to do it and will report back here. "
            "If I am not back in a minute, start me by hand: it happens as I start."
        )
        # In the background, so this command finishes before its bot goes away.
        self._restart = asyncio.create_task(self.bot.close())

    async def _request_close(self, season: int, channel_id: int) -> bool:
        """Draw the lottery a last time and ask for the close. The caller restarts the bot.

        Returns:
            ``False`` if that season is already closed.
        """
        cog = self.bot.get_cog("Lottery")
        if cog is not None and (await self.db.lottery_state()).entrants:
            await cog.run_draw()  # type: ignore[attr-defined]
        return await self.db.request_season_close(season, channel_id)

    # ----------------------------------------------------------- New Year --

    async def close_at_new_year(self) -> None:
        """Close last year's season if this is January 1 and nobody has yet.

        Only ever on January 1. A bot that was down all that day leaves the
        season to ``$closeseason``, rather than wiping an economy people have
        been playing in for days without anyone having asked.
        """
        today = self.today()
        if not self.settings.season_auto_close or (today.month, today.day) != (1, 1):
            return
        closing = economy.closing_season(today)
        if await self.db.season_requested(closing) or not await self.db.net_worths(0):
            return
        if await self._request_close(closing, OWNER_DM):
            log.info("Season %d is over; restarting to close it", closing)
            # In the background, because closing the bot cancels this timer.
            self._restart = asyncio.create_task(self.bot.close())

    @tasks.loop(hours=24)
    async def season_loop(self) -> None:
        """Look for the New Year every midnight."""
        try:
            await self.close_at_new_year()
        except Exception:
            # A failed run must not kill the loop, or next year is missed.
            log.exception("Could not close the season; use the closeseason command")

    @season_loop.before_loop
    async def _before_season_loop(self) -> None:
        """Wait for the gateway, then catch up if the bot was down at midnight."""
        try:
            await self.bot.wait_until_ready()
        except RuntimeError:
            log.debug("No gateway connection; the season timer will not run")
            self.season_loop.cancel()
            return
        # A start that has just tried and failed must not try again, or the bot
        # would restart all day. The owner has been told.
        if not self._just_tried:
            await self.season_loop.coro(self)

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        """Report a season closed during startup, once."""
        close, self.bot.season_close = self.bot.season_close, None
        if close is None:
            return
        if close.accounts is None:
            await self._report(
                close.channel_id,
                f"Could not close season {close.season}. Nothing was wiped and the season is "
                "still running. The error is in the log.",
            )
            return
        await self._report(
            close.channel_id,
            f"Season {close.season} is closed with {close.accounts:,} accounts archived. "
            f"The backup is `{close.backup}`, beside the database.",
        )
        if self.settings.lottery_announce_channel_id is not None:
            await self._report(
                self.settings.lottery_announce_channel_id,
                embed=embeds.leaderboard_embed(
                    f"🏁 Season {close.season} final standings",
                    "The season is over and the economy has been reset. Everyone starts again "
                    f"with {embeds.money(economy.STARTING_BANK)}. Achievements are kept.",
                    await self.db.season_standings(close.season),
                    self.timezone,
                ),
            )

    async def _report(
        self, channel_id: int, content: str | None = None, *, embed: discord.Embed | None = None
    ) -> None:
        """Post to a channel or the owner, best effort: the season has closed either way."""
        channel: discord.abc.Messageable | None
        try:
            if channel_id == OWNER_DM:
                app = await self.bot.application_info()
                owner = app.team.owner_id if app.team else app.owner.id
                channel = await self.bot.fetch_user(owner) if owner else None
            else:
                channel = await self.resolve_channel(channel_id)
            if channel is None:
                return
            await channel.send(content, embed=embed)  # type: ignore[arg-type]
        except discord.HTTPException:
            log.warning("Could not post the season close to %d", channel_id)

    @commands.command(name="pot")
    async def pot(
        self, ctx: commands.Context[FlyconomyBot], amount: commands.Range[int, 0]
    ) -> None:
        """Set the lottery pot to an exact amount, and report what it was."""
        before = await self.db.set_pot(amount)
        await ctx.send(f"Lottery pot set to {embeds.money(amount)} (was {embeds.money(before)}).")

    @commands.command(name="guide")
    async def guide(self, ctx: commands.Context[FlyconomyBot], action: str | None = None) -> None:
        """Publish the economy guide now, instead of waiting for a restart.

        Bare, this does what startup does: post anything missing and edit any
        section whose text has changed. ``$guide repost`` deletes the existing
        messages and sends them again, which is how you move the guide to the
        bottom of a channel that has scrolled past it.

        Args:
            ctx: Invocation context.
            action: ``repost`` to re-send rather than edit. Anything else is
                rejected, so a typo cannot silently do the milder thing.

        Raises:
            commands.BadArgument: If ``action`` is neither omitted nor ``repost``.
        """
        if action is not None and action.lower() != "repost":
            raise commands.BadArgument(f"{action!r} is not an action. Use `repost`, or nothing.")

        cog = self.bot.get_cog("Guide")
        if cog is None:  # pragma: no cover - the extension is always loaded
            await ctx.send("The guide is not loaded.")
            return

        async with ctx.typing():
            outcome = await cog.publish(repost=action is not None)  # type: ignore[attr-defined]

        if outcome.problem:
            await ctx.send(f"Did not publish the guide: {outcome.problem}.")
            return
        if not outcome.changed:
            await ctx.send(f"The guide is already current across {outcome.unchanged} messages.")
            return

        parts = [
            f"{outcome.posted} posted" if outcome.posted else "",
            f"{outcome.edited} edited" if outcome.edited else "",
            f"{outcome.unchanged} unchanged" if outcome.unchanged else "",
            f"{outcome.removed} removed" if outcome.removed else "",
        ]
        await ctx.send(f"Published the guide: {', '.join(part for part in parts if part)}.")

    @commands.command(name="market", hidden=True)
    async def market(self, ctx: commands.Context[FlyconomyBot], direction: str) -> None:
        """Start a Flyxcoin bull or bear run on demand, or call one off.

        Hidden as well as owner-only. Every other command in this cog is kept
        out of a member's ``$help`` by its check, which is enough for a
        maintenance command whose existence is not interesting. This one is
        different: knowing the market can be steered at all changes how a
        member reads a run, so it is left out of the listing entirely.

        Usable from a DM with the bot, like every prefix command. Nothing here
        needs a guild -- the market is server-wide and the caller is identified
        by ``is_owner`` rather than by any membership.

        The run is armed rather than played out: the price starts moving on the
        next scheduled tick, up to :data:`economy.FLX_TICK_MINUTES` minutes
        away, through the same code path a spontaneous run takes. Its length is
        drawn from the same distribution too, so nothing about it reads as
        different from one the market started on its own -- including that the
        creator's run DM does not fire, since by then the market is already in
        the regime the notice is watching for.

        ``neutral`` is the way back: it ends a run in flight, and the price
        comes home the way one that ended on its own does. See
        :func:`steer_market`.

        Args:
            ctx: Invocation context.
            direction: ``bull``, ``bear``, or ``neutral``.

        Raises:
            commands.BadArgument: If ``direction`` is none of those.
        """
        wanted = economy.parse_market_target(direction)
        if wanted is None:
            raise commands.BadArgument(
                f"{direction!r} is not a direction. Use `bull`, `bear`, or `neutral`."
            )
        await ctx.send(await steer_market(self.db, wanted, self.rng))


async def steer_market(db: Database, wanted: economy.MarketRegime, rng: random.Random) -> str:
    """Arm a run, or call one off, and say what happened.

    The one path every way of steering the market goes through -- ``$market``
    and the dashboard's buttons -- so a run started from either is the same
    run. Nothing here moves the price: arming one leaves the next tick to start
    it, and calling one off clears only the regime, so the price comes home
    through the ordinary calm tick's snapback exactly as a run that reached its
    goal does. See :func:`economy.start_run` and :func:`economy.end_run`.

    Args:
        db: The open database.
        wanted: ``bull`` or ``bear`` to arm a run, ``calm`` to end one.
        rng: Random source for the run's length.

    Returns:
        A one-line report for the owner.
    """

    def step(market: economy.MarketState) -> economy.MarketState:
        if wanted == "calm":
            return economy.end_run(market)
        if market.regime != "calm":
            return market
        return economy.start_run(market, wanted, rng)

    # One transaction, so a tick landing mid-steer cannot undo it or be undone.
    state, started = await db.update_market(step)
    if wanted == "calm":
        if state.regime == "calm":
            return f"No run is going. Flyxcoin is at {embeds.money(state.price)}."
        ticks = economy.flx_snapback_ticks(state.price)
        if ticks:
            recovery = (
                f"The price is hauled home over about the next "
                f"{ticks * economy.FLX_TICK_MINUTES} minutes."
            )
        else:
            recovery = "The price is already back in its normal band."
        return f"Called off the {state.regime} run at {embeds.money(state.price)}. {recovery}"

    if state.regime != "calm":
        # Refused rather than replaced: overwriting a run in flight would
        # cut it short for everyone watching, and the caller almost
        # certainly did not know one was running.
        return f"A {state.regime} run is already going, {embeds.ticks_left(state.ticks_left)}."

    return (
        f"Armed a {wanted} run of up to {started.ticks_left} ticks at "
        f"{embeds.money(started.price)}. It starts on the next tick."
    )


async def setup(bot: FlyconomyBot) -> None:
    """Register the cog with the bot."""
    await bot.add_cog(Admin(bot))
