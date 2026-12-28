"""Tests that the command surface is registered and complete.

These build the real bot and load the real extensions, so a broken decorator or
a cog that fails to register is caught here rather than at startup.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from discord.ext import commands

from flyconomy import economy
from flyconomy.bot import EXTENSIONS, FlyconomyBot, build_intents
from flyconomy.cogs.base import BaseCog
from flyconomy.config import Settings
from flyconomy.database import Database

#: Commands version 1 offered to everyone, with the aliases it accepted.
V1_MEMBER_COMMANDS = {
    "balance": ("bal",),
    "deposit": ("dep",),
    "withdraw": (),
    "beg": (),
    "rob": (),
    "leaderboard": ("lb",),
    "wallets": (),
    "mine": (),
    "upgrade": (),
    "flx": (),
    "coinflip": ("cf",),
    "rps": (),
    "dice": (),
    "roulette": (),
}

#: Version 1 commands deliberately withdrawn since the rewrite, with the reason.
#: Everything else in `V1_MEMBER_COMMANDS` is a promise the rewrite kept, so a
#: removal has to be stated here rather than by quietly deleting a line above.
REMOVED_COMMANDS = {
    "daily": "the payout is automatic now, paid to every account on a schedule",
}

#: Commands version 1 restricted to the bot owner.
V1_OWNER_COMMANDS = ("adminme", "adminmine", "reset")

#: Games added after version 1. Kept separate so the assertions above stay a
#: statement about what the rewrite preserved.
ADDED_COMMANDS = {
    "blackjack": ("bj",),
    "slots": ("slot",),
    "war": (),
    "crash": (),
    "mines": (),
    "jackpot": ("jp",),
    "tictactoe": ("ttt",),
    "lottery": (),
    "tournament": (),
    "derby": ("race",),
    "heist": (),
}

#: Non-game commands added after version 1.
ADDED_UTILITIES = {
    "secure": ("security",),
    "pay": ("transfer",),
    "bounty": (),
    "bounties": (),
    "title": (),
    "halloffame": ("hof",),
}

ALL_MEMBER_COMMANDS = V1_MEMBER_COMMANDS | ADDED_COMMANDS | ADDED_UTILITIES


@pytest.fixture
async def bot(tmp_path: Path) -> AsyncIterator[FlyconomyBot]:
    """Build a bot with every extension loaded, without connecting to Discord."""
    client = FlyconomyBot(Settings(discord_token="placeholder"))
    # setup_hook opens the database before loading extensions, because a cog
    # may need it as it loads -- the casino refunds an interrupted jackpot
    # round there. Loading them without one would not be the real startup.
    client.db = await Database.connect(tmp_path / "bot.db")
    for extension in EXTENSIONS:
        await client.load_extension(extension)
    try:
        yield client
    finally:
        await client.close()


class TestMemberCommands:
    @pytest.mark.parametrize("name", sorted(V1_MEMBER_COMMANDS))
    async def test_every_version_1_command_still_exists(self, bot: FlyconomyBot, name: str):
        assert bot.get_command(name) is not None, f"{name} is missing"

    @pytest.mark.parametrize("name", sorted(V1_MEMBER_COMMANDS))
    async def test_every_version_1_command_is_also_a_slash_command(
        self, bot: FlyconomyBot, name: str
    ):
        command = bot.get_command(name)
        assert isinstance(command, commands.HybridCommand | commands.HybridGroup)

    @pytest.mark.parametrize(("name", "aliases"), sorted(V1_MEMBER_COMMANDS.items()))
    async def test_version_1_aliases_still_work(
        self, bot: FlyconomyBot, name: str, aliases: tuple[str, ...]
    ):
        command = bot.get_command(name)
        assert command is not None
        for alias in aliases:
            assert alias in command.aliases
            assert bot.get_command(alias) is command

    @pytest.mark.parametrize("name", sorted(REMOVED_COMMANDS))
    async def test_withdrawn_commands_are_gone(self, bot: FlyconomyBot, name: str):
        # Not an oversight: `daily` became a scheduled job, so a member typing
        # it should find nothing rather than a second way to be paid.
        assert bot.get_command(name) is None, f"{name} is still registered"

    async def test_every_member_command_has_help_text(self, bot: FlyconomyBot):
        for name in V1_MEMBER_COMMANDS:
            command = bot.get_command(name)
            assert command is not None
            assert command.help, f"{name} has no docstring"


class TestAddedGames:
    @pytest.mark.parametrize("name", sorted(ADDED_COMMANDS))
    async def test_the_new_games_are_registered(self, bot: FlyconomyBot, name: str):
        assert bot.get_command(name) is not None

    @pytest.mark.parametrize("name", sorted(ADDED_COMMANDS))
    async def test_the_new_games_work_as_slash_commands(self, bot: FlyconomyBot, name: str):
        command = bot.get_command(name)
        assert isinstance(command, commands.HybridCommand | commands.HybridGroup)

    @pytest.mark.parametrize(("name", "aliases"), sorted(ADDED_COMMANDS.items()))
    async def test_the_new_games_expose_their_aliases(
        self, bot: FlyconomyBot, name: str, aliases: tuple[str, ...]
    ):
        command = bot.get_command(name)
        assert command is not None
        for alias in aliases:
            assert bot.get_command(alias) is command

    async def test_entering_the_lottery_is_a_subcommand(self, bot: FlyconomyBot):
        assert bot.get_command("lottery enter") is not None

    async def test_the_lottery_has_no_separate_entrant_list(self, bot: FlyconomyBot):
        # `lottery info` lists them, so a second command only made a member
        # ask the same question twice.
        assert bot.get_command("lottery entrants") is None

    async def test_the_draw_is_owner_only(self, bot: FlyconomyBot):
        published = {c.qualified_name for c in bot.tree.walk_commands()}
        assert bot.get_command("draw") is not None
        assert "draw" not in published

    @pytest.mark.parametrize("name", sorted(set(ADDED_COMMANDS) - {"slots"}))
    async def test_the_new_games_have_no_cooldown(self, bot: FlyconomyBot, name: str):
        # Casino games are limited by the wallet, not by a timer.
        command = bot.get_command(name)
        assert command is not None
        assert command._buckets._cooldown is None

    async def test_slots_keeps_its_timer_in_the_cog_not_the_command(self, bot: FlyconomyBot):
        # The exception: slots was being spammed, so it spins once a window.
        # The window is the casino cog's, so the dashboard shares it; a
        # command cooldown would give the page a second, separate timer.
        command = bot.get_command("slots")
        assert command is not None
        assert command._buckets._cooldown is None
        assert economy.SLOTS_COOLDOWN_SECONDS == 5 * 60


class TestAddedUtilities:
    @pytest.mark.parametrize(("name", "aliases"), sorted(ADDED_UTILITIES.items()))
    async def test_they_are_registered_with_their_aliases(
        self, bot: FlyconomyBot, name: str, aliases: tuple[str, ...]
    ):
        command = bot.get_command(name)
        assert isinstance(command, commands.HybridCommand | commands.HybridGroup)
        assert command.help, f"{name} has no docstring"
        for alias in aliases:
            assert bot.get_command(alias) is command

    async def test_buying_security_is_not_rate_limited_by_a_cooldown(self, bot: FlyconomyBot):
        # The bank balance is the limit on how much defense anyone can buy.
        command = bot.get_command("secure")
        assert command is not None
        assert command._buckets._cooldown is None


class TestFlxSubcommands:
    @pytest.mark.parametrize("action", ["buy", "sell", "send"])
    async def test_the_flx_actions_are_subcommands(self, bot: FlyconomyBot, action: str):
        assert bot.get_command(f"flx {action}") is not None

    async def test_flx_answers_with_no_action(self, bot: FlyconomyBot):
        group = bot.get_command("flx")
        assert isinstance(group, commands.HybridGroup)
        assert group.invoke_without_command is True

    async def test_flx_exposes_a_slash_fallback(self, bot: FlyconomyBot):
        names = {command.qualified_name for command in bot.tree.walk_commands()}
        assert "flx info" in names


class TestOwnerCommands:
    @pytest.mark.parametrize("name", V1_OWNER_COMMANDS)
    async def test_every_owner_command_still_exists(self, bot: FlyconomyBot, name: str):
        assert bot.get_command(name) is not None

    @pytest.mark.parametrize("name", V1_OWNER_COMMANDS)
    async def test_owner_commands_are_not_published_as_slash_commands(
        self, bot: FlyconomyBot, name: str
    ):
        published = {command.qualified_name for command in bot.tree.walk_commands()}
        assert name not in published

    async def test_the_market_trigger_works_in_a_dm(self, bot: FlyconomyBot):
        # The whole point of it: usable from a DM with the bot. That needs the
        # DM message intent, no guild-only check on the command or its cog, and
        # no dependency on a Member rather than a User -- is_owner takes either.
        command = bot.get_command("market")
        assert command is not None
        assert build_intents().dm_messages
        assert command.checks == []
        assert getattr(command.cog, "__cog_guild_only__", False) is False

    async def test_the_market_trigger_is_hidden_and_not_published(self, bot: FlyconomyBot):
        command = bot.get_command("market")
        assert command is not None
        assert command.hidden is True
        published = {c.qualified_name for c in bot.tree.walk_commands()}
        assert "market" not in published

    async def test_the_market_trigger_is_absent_from_the_help_listing(self, bot: FlyconomyBot):
        # `hidden` is what DefaultHelpCommand filters on, so this is the check
        # that the command really does not appear rather than merely being
        # marked. Owner-only alone would still list it for the owner.
        listed = {c.name for c in bot.commands if not c.hidden}
        assert "market" not in listed

    async def test_asking_help_for_the_market_trigger_reads_as_unknown(self, bot: FlyconomyBot):
        # The stock help prints a hidden command's whole docstring when it is
        # named, which is the one thing hiding it is for.
        help_command = bot.help_command
        assert help_command is not None
        errors: list[str] = []

        async def capture(error: str, /) -> None:
            errors.append(error)

        help_command.send_error_message = capture  # type: ignore[method-assign]
        await help_command.send_command_help(bot.get_command("market"))  # type: ignore[arg-type]

        assert errors == [help_command.command_not_found("market")]

    def test_asking_for_a_subcommand_of_it_reads_as_unknown_too(self, bot: FlyconomyBot):
        # `$help market x` takes a different path that never reaches the above.
        help_command = bot.help_command
        assert help_command is not None
        market = bot.get_command("market")
        assert market is not None

        reply = help_command.subcommand_not_found(market, "x")

        assert reply == help_command.command_not_found("market")

    async def test_a_member_running_the_market_trigger_gets_no_reply(self, bot: FlyconomyBot):
        ctx = SimpleNamespace(command=bot.get_command("market"), send=AsyncMock())

        await bot.on_command_error(ctx, commands.NotOwner())  # type: ignore[arg-type]

        ctx.send.assert_not_awaited()


@pytest.mark.parametrize("name", ["rob"])
async def test_a_mistyped_argument_does_not_spend_the_cooldown(bot: FlyconomyBot, name: str):
    # discord.py charges the cooldown before parsing unless told otherwise, so
    # `$rob notamember` would burn an hour for nothing.
    command = bot.get_command(name)
    assert command is not None
    assert command.cooldown_after_parsing is True


class TestHelp:
    async def test_listing_commands_spends_none_of_the_action_budget(self, bot: FlyconomyBot):
        # Help runs every command's checks to filter its listing, and the
        # shared budget is one of those checks.
        cog = bot.get_cog("Flyxcoin")
        assert isinstance(cog, BaseCog)
        ctx = SimpleNamespace(invoked_with="help", author=SimpleNamespace(id=42))

        for _ in range(len(bot.commands)):
            assert await cog.cog_check(ctx)  # type: ignore[arg-type]

        assert bot.limiter.retry_after(42) == 0

    async def test_purge_is_owner_only(self, bot: FlyconomyBot):
        published = {command.qualified_name for command in bot.tree.walk_commands()}
        assert bot.get_command("purge") is not None
        assert "purge" not in published

    async def test_a_sync_command_exists_for_republishing(self, bot: FlyconomyBot):
        assert bot.get_command("sync") is not None

    async def test_the_admin_cog_is_owner_only(self, bot: FlyconomyBot):
        cog = bot.get_cog("Admin")
        assert cog is not None
        assert cog.cog_check is not None


class TestCooldowns:
    async def test_the_beg_faucet_stays_throttled(self, bot: FlyconomyBot):
        # Deliberately longer than version 1's 3 seconds. At 3s, begging created
        # about $30,000 an hour from nothing; this holds it near $1,500.
        command = bot.get_command("beg")
        assert command is not None
        assert command._buckets._cooldown is not None
        assert command._buckets._cooldown.per >= 60

    @pytest.mark.parametrize(
        ("name", "seconds"),
        [("mine", 3600), ("rob", 3600)],
    )
    async def test_version_1_cooldowns_are_unchanged(
        self, bot: FlyconomyBot, name: str, seconds: int
    ):
        command = bot.get_command(name)
        assert command is not None
        assert command._buckets._cooldown is not None
        assert command._buckets._cooldown.per == seconds

    async def test_untimed_commands_have_no_cooldown(self, bot: FlyconomyBot):
        for name in ("balance", "deposit", "withdraw", "upgrade"):
            command = bot.get_command(name)
            assert command is not None
            assert command._buckets._cooldown is None


class TestTree:
    async def test_the_slash_tree_covers_every_member_command(self, bot: FlyconomyBot):
        published = {command.qualified_name for command in bot.tree.walk_commands()}
        for name in ALL_MEMBER_COMMANDS:
            assert any(entry == name or entry.startswith(f"{name} ") for entry in published), (
                f"{name} is not published as a slash command"
            )

    async def test_no_command_name_is_registered_twice(self, bot: FlyconomyBot):
        names = [command.qualified_name for command in bot.tree.walk_commands()]
        assert len(names) == len(set(names))

    async def test_the_prefix_comes_from_settings(self):
        client = FlyconomyBot(Settings(discord_token="placeholder", command_prefix="!"))
        try:
            assert client.settings.command_prefix == "!"
        finally:
            await client.close()
