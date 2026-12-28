"""Shared base class for the command cogs."""

from __future__ import annotations

import datetime
import logging
import random
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

import discord
from discord.ext import commands

from flyconomy import economy, events
from flyconomy.errors import RateLimitedError
from flyconomy.views import split_house_take

log = logging.getLogger(__name__)

if TYPE_CHECKING:
    from flyconomy.bot import FlyconomyBot
    from flyconomy.config import Settings
    from flyconomy.database import Database
    from flyconomy.ratelimit import SlidingWindowLimiter


class BaseCog(commands.Cog):
    """A cog with typed access to the bot's database and settings.

    Attributes:
        bot: The running client.
        rng: Random source for game outcomes. Tests replace this with a seeded
            instance to make outcomes deterministic.
    """

    def __init__(self, bot: FlyconomyBot) -> None:
        """Bind the cog to a running bot."""
        self.bot = bot
        # The OS source, because outcomes are public: a Mersenne Twister can be
        # rebuilt from enough of them, and then every later game is known.
        self.rng: random.Random = random.SystemRandom()

    @property
    def db(self) -> Database:
        """The open database."""
        return self.bot.db

    @property
    def settings(self) -> Settings:
        """The bot's runtime configuration."""
        return self.bot.settings

    @property
    def timezone(self) -> str:
        """IANA timezone used for embed timestamps."""
        return self.bot.settings.timezone

    def today(self) -> datetime.date:
        """The calendar day in the bot's timezone."""
        return datetime.datetime.now(ZoneInfo(self.timezone)).date()

    @property
    def table_limit(self) -> int:
        """The most one wager may stake today, which is higher on December 31."""
        return economy.table_limit(self.settings.max_bet, self.today())

    @property
    def event(self) -> events.Event | None:
        """The server event running right now, or ``None``."""
        cog = self.bot.get_cog("Events")
        return cog.current() if cog is not None else None  # type: ignore[attr-defined]

    @property
    def limiter(self) -> SlidingWindowLimiter:
        """The shared per-member action budget."""
        return self.bot.limiter

    def claim_cooldown(self, command: commands.Command[Any, ..., Any], user_id: int) -> None:
        """Use up a member's turn at ``command`` without running it.

        For the website, which does what the command does. The command keeps
        its own timer, so there is one wait however it is used and not one each.

        Raises:
            commands.CommandOnCooldown: If they have not waited long enough.
        """
        # discord.py keys a user's bucket on `.author.id`, which is all this is.
        who: Any = SimpleNamespace(author=SimpleNamespace(id=user_id))
        bucket = command._buckets.get_bucket(who)
        if bucket is not None:
            wait = bucket.update_rate_limit()
            if wait:
                raise commands.CommandOnCooldown(bucket, wait, commands.BucketType.user)

    def cooldown_left(self, command: commands.Command[Any, ..., Any], user_id: int) -> float:
        """Seconds until a member may use ``command`` again, zero if they may now."""
        who: Any = SimpleNamespace(author=SimpleNamespace(id=user_id))
        bucket = command._buckets.get_bucket(who)
        return bucket.get_retry_after() if bucket is not None else 0.0

    async def resolve_channel(self, channel_id: int) -> discord.abc.Messageable | None:
        """Look up a channel the bot posts to on its own, without a command.

        Best effort by design: every caller is a background job whose real work
        has already happened -- a paid-out draw, a guide the database already
        records -- so an unreachable channel is logged and skipped rather than
        raised. There is no invocation left to report an error to.

        Args:
            channel_id: The channel's Discord snowflake.

        Returns:
            The channel, or ``None`` if it cannot be reached or cannot be
            posted to.
        """
        channel = self.bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except (discord.HTTPException, discord.InvalidData):
                log.warning("Channel %d is not reachable", channel_id)
                return None

        if not isinstance(channel, discord.abc.Messageable):
            log.warning("Channel %d cannot receive messages", channel_id)
            return None
        return channel

    async def resolve_user(self, user_id: int) -> discord.User | None:
        """Look up a member the bot DMs on its own, without a command.

        The sibling of :meth:`resolve_channel`, and best effort for the same
        reason: every caller is a background job whose real work has already
        happened, so there is no invocation left to report a failure to. A DM
        can also fail permanently and legitimately -- a bot may only DM someone
        who shares a guild with it and who accepts DMs from server members -- so
        an unreachable recipient is logged and skipped rather than raised.

        Args:
            user_id: The member's Discord snowflake.

        Returns:
            The user, or ``None`` if they cannot be reached.
        """
        user = self.bot.get_user(user_id)
        if user is None:
            try:
                user = await self.bot.fetch_user(user_id)
            except discord.HTTPException:
                log.warning("User %d is not reachable", user_id)
                return None
        return user

    async def rake(self, house_take: int) -> None:
        """Split the house's take between the lottery pot and the creator tax.

        The remainder, after both shares, is still destroyed — the creator tax
        is carved out of that destroyed portion rather than added on top, so
        the total taken from a loss does not change.

        Args:
            house_take: What the house won on a wager, negative when the player
                won. A player win contributes to neither share — ``add_to_pot``
                and the tax below both ignore non-positive amounts, and neither
                is ever clawed back out.
        """
        await split_house_take(
            self.db,
            house_take,
            rake=self.settings.lottery_rake,
            creator_tax_rate=self.settings.creator_tax_rate,
            creator_tax_user_id=self.settings.creator_tax_user_id,
        )

    async def cog_check(self, ctx: commands.Context[FlyconomyBot]) -> bool:  # type: ignore[override]
        """Spend one action from the member's budget.

        Applied to every command in every cog that inherits this, so a member
        cannot escape it by rotating between commands. It also covers the
        commands that refund their own cooldown when they decline to act, such
        as mining without a miner, which would otherwise loop for free.

        This briefly deferred every interaction unconditionally, trading
        Discord's 3-second response deadline for a 15-minute one, to cover two
        problems: reads could get stuck queued behind a slow write on what was
        then a single shared database connection, and this host's DNS resolver
        was separately adding several seconds to every outbound call the bot
        made. Both are fixed at the source now — reads have their own
        connection (see ``database.py``), and the resolver is pinned in
        ``compose.yaml`` — so the blanket defer was left costing every command
        a second network round trip (an ack, then a followup) for no
        remaining benefit; removed rather than kept "just in case", since
        ``bot.py`` still logs any command whose total time is worth noticing,
        so a real regression here shows up in the logs rather than being
        silently papered over by making every command feel slower.

        Args:
            ctx: Invocation context.

        Returns:
            ``True`` when the member has budget left.

        Raises:
            RateLimitedError: If the member is acting too quickly.
        """
        # `$help` runs every command's checks to decide what to list. That is
        # not a member acting, and charging for it spent the whole budget on
        # the first few commands and hid the rest.
        if ctx.invoked_with == "help":
            return True

        wait = self.limiter.acquire(ctx.author.id)
        if wait:
            raise RateLimitedError(wait)

        ctx.flyconomy_started_at = time.monotonic()  # type: ignore[attr-defined]
        return True
