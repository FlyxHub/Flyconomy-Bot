"""Flyxcoin mining, miner upgrades, and the Flyxcoin market."""

from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from flyconomy import economy, embeds, events
from flyconomy.bot import FlyconomyBot
from flyconomy.cogs.base import BaseCog


class Mining(BaseCog, name="Flyxcoin"):
    """Mine, upgrade, and trade Flyxcoin."""

    @commands.hybrid_command(name="mine")  # type: ignore[arg-type]
    @commands.cooldown(1, economy.MINE_COOLDOWN_SECONDS, commands.BucketType.user)
    async def mine(self, ctx: commands.Context[FlyconomyBot]) -> None:
        """Use your Flyxcoin miner to mine Flyxcoin."""
        event = self.event
        mined = await self.dig(ctx.author.id)
        if mined is None:
            await ctx.send("You need to buy a Flyxcoin miner to mine! Try `/upgrade`.")
            ctx.command.reset_cooldown(ctx)  # type: ignore[union-attr]
            return
        if not mined:
            await ctx.send("You mined nothing.")
            return
        suffix = "" if mined == 1 else "s"
        boosted = f" {event.emoji} {event.name}!" if event is events.GOLD_RUSH else ""
        await ctx.send(f"You mined {mined} Flyxcoin{suffix}!{boosted}")

    async def dig(self, user_id: int) -> int | None:
        """Run a member's miner once: ``mine`` for the command and the website alike.

        The caller has already claimed the cooldown.

        Returns:
            Coins mined and credited, or ``None`` if they own no miner.
        """
        account = await self.db.get_account(user_id)
        if account.miner == 0:
            return None
        if user_id in self.settings.always_mine_user_ids:
            mined = 1
        else:
            mined = economy.roll_mine(account.miner, self.rng)
        if mined:
            mined = events.mine_yield(mined, self.event)
            await self.db.add_crypto(user_id, mined)
        return mined

    @commands.hybrid_command(name="upgrade")  # type: ignore[arg-type]
    async def upgrade(self, ctx: commands.Context[FlyconomyBot]) -> None:
        """Upgrade your Flyxcoin miner, paying from your bank balance."""
        account = await self.db.get_account(ctx.author.id)
        cost = economy.upgrade_cost(account.miner)
        if cost is None:
            await ctx.send("Your miner is already at the maximum level.")
            return

        if account.bank < cost:
            await ctx.send(
                f"Upgrading to level {account.miner + 1} costs {embeds.money(cost)} "
                f"from your bank, but you only have {embeds.money(account.bank)}."
            )
            return

        bought = await self.db.buy_miner_upgrade(ctx.author.id)
        if bought is None:  # pragma: no cover - only when two upgrades race
            await ctx.send("Your miner is already at the maximum level.")
            return

        level, paid = bought
        chance = economy.mine_chance_percent(level)
        await ctx.send(
            f"Miner upgraded to level {level} for {embeds.money(paid)}! "
            f"You have a {chance}% chance of mining a Flyxcoin."
        )

    @commands.hybrid_group(name="flx", fallback="info", invoke_without_command=True)  # type: ignore[arg-type]
    async def flx(self, ctx: commands.Context[FlyconomyBot]) -> None:
        """Show how much Flyxcoin is in circulation and its current price."""
        total = await self.db.total_crypto()
        price = await self.db.get_flx_price()
        holders = await self.db.top_crypto()
        await ctx.send(
            embed=embeds.circulation_embed(
                total, price, self.timezone, self.settings.max_flx_buy, holders
            )
        )

    @flx.command(name="buy")  # type: ignore[arg-type]
    @app_commands.describe(amount="Coins to buy. Defaults to as many as you can afford.")
    async def flx_buy(
        self,
        ctx: commands.Context[FlyconomyBot],
        amount: commands.Range[int, 1] | None = None,
    ) -> None:
        """Buy Flyxcoin with money from your bank account, at the live price."""
        account = await self.db.get_account(ctx.author.id)
        # The buying cap resets at the bot's midnight, the same key the daily
        # interest claims, rather than on a rolling window.
        day = self.today().isoformat()
        cap = self.settings.max_flx_buy
        remaining = economy.flx_buy_allowance(
            await self.db.coins_bought_today(day, ctx.author.id), cap
        )

        # An omitted amount means "as much as I can", which the day's limit
        # caps as much as the bank does. Naming an amount over the limit is
        # still refused rather than quietly trimmed, so nobody is charged for a
        # different purchase than the one they asked for.
        if amount is None:
            amount = min(economy.affordable_flx(account.bank, account.flx_price), remaining)
            if not amount and remaining:
                await ctx.send(
                    f"One Flyxcoin costs {embeds.money(account.flx_price)} and you have "
                    f"{embeds.money(account.bank)} in the bank."
                )
                return

        if not amount:
            await ctx.send(
                f"You have bought your {cap:,} Flyxcoin for today. The limit resets at midnight."
            )
            return

        cost = await self.db.buy_crypto(ctx.author.id, amount, day, cap)
        await ctx.send(f"You purchased {amount:,} Flyxcoin for {embeds.money(cost)}!")

    @flx.command(name="sell")  # type: ignore[arg-type]
    @app_commands.describe(amount="Coins to sell. Defaults to everything you hold.")
    async def flx_sell(
        self,
        ctx: commands.Context[FlyconomyBot],
        amount: commands.Range[int, 1] | None = None,
    ) -> None:
        """Sell Flyxcoin, crediting the proceeds to your bank account."""
        account = await self.db.get_account(ctx.author.id)
        amount = amount or account.crypto
        if not amount:
            await ctx.send("You do not have any Flyxcoin to sell.")
            return

        proceeds = await self.db.sell_crypto(ctx.author.id, amount)
        await ctx.send(f"You sold {amount:,} Flyxcoin for {embeds.money(proceeds)}")

    @flx.command(name="pnl")  # type: ignore[arg-type]
    async def flx_pnl(self, ctx: commands.Context[FlyconomyBot]) -> None:
        """Show what your Flyxcoin cost and how much you have made on it."""
        account = await self.db.get_account(ctx.author.id)
        await ctx.send(embed=embeds.flx_pnl_embed(account, ctx.author, self.timezone))

    @flx.command(name="send")  # type: ignore[arg-type]
    @app_commands.describe(member="Who receives the coins.", amount="Coins to send.")
    async def flx_send(
        self,
        ctx: commands.Context[FlyconomyBot],
        member: discord.Member,
        amount: commands.Range[int, 1],
    ) -> None:
        """Send Flyxcoin to another member."""
        if member.id == ctx.author.id:
            await ctx.send("You cannot send Flyxcoin to yourself.")
            return
        if member.bot:
            await ctx.send("Bots do not have accounts.")
            return

        await self.db.transfer_crypto(ctx.author.id, member.id, amount)
        await ctx.send(f"You sent {amount:,} Flyxcoin to {member.mention}")


async def setup(bot: FlyconomyBot) -> None:
    """Register the cog with the bot."""
    await bot.add_cog(Mining(bot))
