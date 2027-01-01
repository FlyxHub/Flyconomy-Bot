"""Builders for the embeds and message strings the bot sends.

Keeping presentation here means the cogs stay focused on rules, and the bot has
one place that decides what a balance or an error looks like.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Final
from zoneinfo import ZoneInfo

import discord

from flyconomy import (
    achievements,
    blackjack,
    crash,
    derby,
    economy,
    events,
    heist,
    jackpot,
    mines,
    tictactoe,
    tournament,
)
from flyconomy.database import (
    Account,
    DailyPayout,
    JackpotState,
    LeaderboardEntry,
    LotteryState,
    TournamentEntry,
    TournamentResult,
)
from flyconomy.economy import Card

#: The bot's brand color, carried over from version 1.
BRAND_COLOR = discord.Color(0x13FF00)

#: Color for refusals and failures.
ERROR_COLOR = discord.Color(0xFF4444)


def now(timezone: str) -> datetime:
    """Return the current time in ``timezone``, for embed footers."""
    return datetime.now(ZoneInfo(timezone))


def money(amount: int) -> str:
    """Format a dollar amount with a thousands separator, such as ``$1,000``."""
    return f"${amount:,}"


def signed_money(amount: int) -> str:
    """Format a gain or loss with its sign, such as ``+$1,000`` or ``-$250``."""
    return f"{'-' if amount < 0 else '+'}{money(abs(amount))}"


def coins(amount: int) -> str:
    """Format a Flyxcoin amount with a thousands separator."""
    return f"{amount:,}"


def balance_embed(
    user: discord.abc.User,
    account: Account,
    timezone: str,
    earned: Sequence[str] = (),
    title: str | None = None,
) -> discord.Embed:
    """Build the embed for the ``balance`` command.

    Args:
        user: The member whose balance is shown.
        account: Their current balances.
        timezone: IANA timezone for the embed timestamp.
        earned: Keys of the achievements they hold, shown as their emoji.
        title: The title they are wearing, if any.

    Returns:
        A populated embed.
    """
    embed = discord.Embed(
        title=f"{user.display_name}'s Balance",
        description=f"**{title}**" if title else None,
        color=BRAND_COLOR,
        timestamp=now(timezone),
    )
    embed.set_thumbnail(url=user.display_avatar.url)
    embed.add_field(name="Wallet:", value=money(account.wallet), inline=True)
    embed.add_field(name="Bank:", value=money(account.bank), inline=True)
    embed.add_field(name="Flyxcoin:", value=coins(account.crypto), inline=False)
    embed.add_field(name="Miner Level:", value=f"Level {account.miner}", inline=True)
    embed.add_field(name="Wallet Security:", value=f"Level {account.security}", inline=True)
    embed.add_field(name="Total Net Worth", value=money(account.net_worth), inline=False)
    held = [a.emoji for a in achievements.ALL if a.key in earned]
    embed.add_field(
        name=f"Achievements ({len(held)}/{len(achievements.ALL)})",
        value=" ".join(held) or "None yet. Details on the dashboard.",
        inline=False,
    )
    return embed


def event_embed(event: events.Event, ends_at: float, timezone: str) -> discord.Embed:
    """Announce a timed server event, or show the one running."""
    embed = discord.Embed(
        title=f"{event.emoji} {event.name}",
        description=event.blurb,
        color=BRAND_COLOR,
        timestamp=now(timezone),
    )
    embed.add_field(name="Ends", value=f"<t:{int(ends_at)}:R>")
    return embed


def drop_embed(
    amount: int, winner: discord.abc.User | None, *, expired: bool, timezone: str
) -> discord.Embed:
    """Draw a supply drop: waiting, grabbed, or gone."""
    if winner is not None:
        text = f"{winner.mention} grabbed **{money(amount)}**. It's in their wallet, so watch out."
    elif expired:
        text = f"Nobody grabbed the {money(amount)} in time. It's gone."
    else:
        text = f"A briefcase holding **{money(amount)}** just landed. First to grab it keeps it."
    return discord.Embed(
        title=f"{events.SUPPLY_DROP.emoji} {events.SUPPLY_DROP.name}",
        description=text,
        color=BRAND_COLOR,
        timestamp=now(timezone),
    )


def unlocked_text(user: discord.abc.User, unlocked: Sequence[achievements.Achievement]) -> str:
    """Announce achievements a member just earned, one line each."""
    return "\n".join(
        f"🏆 {user.mention} unlocked **{a.emoji} {a.name}**: {a.description}" for a in unlocked
    )


def leaderboard_embed(
    title: str,
    description: str,
    entries: list[LeaderboardEntry],
    timezone: str,
    *,
    empty: str = "Nobody has any money yet.",
) -> discord.Embed:
    """Build a ranked listing embed.

    Args:
        title: Embed title.
        description: One line of context shown above the rankings.
        entries: Ranked entries, highest first.
        timezone: IANA timezone for the embed timestamp.
        empty: What to say when there are no entries.

    Returns:
        A populated embed, or one saying the board is empty.
    """
    if not entries:
        body = empty
    else:
        body = "\n".join(
            f"{rank}. {money(entry.amount)} - <@{entry.user_id}>"
            for rank, entry in enumerate(entries, start=1)
        )
    return discord.Embed(
        title=title,
        description=f"{description}\n\n{body}",
        color=BRAND_COLOR,
        timestamp=now(timezone),
    )


def flx_ticker(price: int, previous: int) -> str:
    """Render a short price-and-trend string, such as ``$10,340 ▲2.1%``.

    Shared by the bot's status and the ``flx`` info embed, so the two always
    agree on how a move reads.

    Args:
        price: The current price.
        previous: The price before the move. Zero reads as no prior price,
            which is shown flat rather than dividing by zero.

    Returns:
        The formatted ticker string.
    """
    if not previous:
        return money(price)
    change = (price - previous) / previous * 100
    arrow = "\N{BLACK UP-POINTING TRIANGLE}" if change > 0 else "\N{BLACK DOWN-POINTING TRIANGLE}"
    if change == 0:
        arrow = "\N{BLACK RIGHT-POINTING TRIANGLE}"
    return f"{money(price)} {arrow}{change:+.1f}%"


def ticks_left(ticks: int) -> str:
    """Render a run's remaining length, such as ``7 ticks left`` or ``final tick``.

    Counted in ticks rather than minutes because a tick is when the price
    actually moves; a minute figure was only ever ticks times five, rounded.

    Args:
        ticks: :attr:`economy.MarketState.ticks_left`.

    Returns:
        The formatted phrase, lower case.
    """
    return "final tick" if ticks == 1 else f"{ticks} ticks left"


def market_run_embed(state: economy.MarketState, timezone: str) -> discord.Embed:
    """Build the DM sent to the creator when a run starts.

    Args:
        state: The market as the tick that started the run left it.
        timezone: IANA timezone for the embed timestamp.

    Returns:
        A populated embed.
    """
    bull = state.regime == "bull"
    label = "📈 Bull run" if bull else "📉 Bear run"
    embed = discord.Embed(
        title=f"{label} has started",
        description=(
            f"Flyxcoin is {'climbing' if bull else 'falling'}, {ticks_left(state.ticks_left)}."
        ),
        color=BRAND_COLOR,
        timestamp=now(timezone),
    )
    embed.add_field(name="Price now:", value=money(state.price), inline=False)
    embed.set_footer(text="You see this because you are the creator.")
    return embed


def circulation_embed(
    total: int,
    price: int,
    timezone: str,
    daily_cap: int,
    holders: list[LeaderboardEntry] | None = None,
) -> discord.Embed:
    """Build the embed shown by ``flx`` with no action.

    Takes the price rather than the whole :class:`economy.MarketState` on
    purpose. This embed used to name the regime, which told a member a run was
    on rather than leaving them to read it off the price -- a bull run is a
    thing to notice and act on, and a label saying so removed the noticing.
    Passing only the price makes the regime impossible to leak back in here by
    accident.

    Args:
        total: Flyxcoin in circulation.
        price: The live Flyxcoin price.
        timezone: IANA timezone for the embed timestamp.
        daily_cap: The most one member may buy in a day.
        holders: The largest holdings, highest first. Amounts are coin counts,
            not money. An empty list is shown as such rather than omitted, so
            the embed keeps the same shape on a server nobody has mined on.

    Returns:
        A populated embed.
    """
    embed = discord.Embed(
        title="Total Flyxcoin in circulation.",
        color=BRAND_COLOR,
        timestamp=now(timezone),
    )
    embed.add_field(name="Current FLX price:", value=money(price), inline=False)
    embed.add_field(name="Total FLX in circulation:", value=coins(total), inline=False)
    embed.add_field(
        name="Total value of all circulating FLX:",
        value=money(economy.flx_cost(total, price)),
    )
    ranking = "\n".join(
        f"{rank}. {coins(entry.amount)} - <@{entry.user_id}>"
        for rank, entry in enumerate(holders or [], start=1)
    )
    embed.add_field(
        name="Largest FLX holders:",
        value=ranking or "Nobody is holding any Flyxcoin.",
        inline=False,
    )
    embed.set_footer(text=f"You can buy up to {daily_cap:,} Flyxcoin a day.")
    return embed


def flx_pnl_embed(account: Account, user: discord.abc.User, timezone: str) -> discord.Embed:
    """Build the embed shown by ``flx pnl``: what a member's coins cost and have made."""
    embed = discord.Embed(
        title=f"{user.display_name}'s Flyxcoin profit", color=BRAND_COLOR, timestamp=now(timezone)
    )
    held = coins(account.crypto)
    if account.crypto:
        held += f", bought at {money(round(account.flx_basis / account.crypto))} each on average"
    embed.add_field(name="Holding:", value=held, inline=False)
    embed.add_field(name="Cost:", value=money(account.flx_basis))
    embed.add_field(
        name="Worth now:", value=money(economy.flx_cost(account.crypto, account.flx_price))
    )
    embed.add_field(
        name="Profit if sold now:", value=signed_money(account.flx_unrealized), inline=False
    )
    embed.add_field(name="Profit from sales this season:", value=signed_money(account.flx_realized))
    embed.set_footer(text="Mined coins cost nothing.")
    return embed


def daily_interest_embed(paid: DailyPayout, rate: float, cap: int, timezone: str) -> discord.Embed:
    """Build the embed announcing that the day's interest has been paid.

    Nobody claims the payout, so this message is the only thing that tells
    members it happened at all. It names the rate and the cap rather than any
    individual figure, because one message covers every account and a member's
    own share is whatever their bank was a moment ago.

    Args:
        paid: What the run credited.
        rate: Fraction of the bank paid, for the explanatory line.
        cap: Ceiling on one account's payout, for the explanatory line.
        timezone: IANA timezone for the embed timestamp.

    Returns:
        A populated embed.
    """
    accounts = f"{paid.accounts:,} account{'' if paid.accounts == 1 else 's'}"
    embed = discord.Embed(
        title="Daily interest paid",
        description=f"{money(paid.total)} paid across {accounts}.",
        color=BRAND_COLOR,
        timestamp=now(timezone),
    )
    embed.add_field(
        name="How it works",
        value=(
            f"Every morning your bank earns {rate:.0%} of its balance, up to "
            f"{money(cap)}. It lands on its own — there is nothing to claim. "
            "Money in your wallet earns nothing."
        ),
        inline=False,
    )
    return embed


def lottery_winner_embed(winner_id: int, amount: int, draw: int, timezone: str) -> discord.Embed:
    """Build the embed announcing a lottery draw's winner.

    Args:
        winner_id: The member who won.
        amount: The pot paid out.
        draw: The draw number that was decided.
        timezone: IANA timezone for the embed timestamp.

    Returns:
        A populated embed.
    """
    embed = discord.Embed(
        title=f"Lottery draw #{draw}",
        description=f"<@{winner_id}> won {money(amount)}!",
        color=BRAND_COLOR,
        timestamp=now(timezone),
    )
    return embed


#: Entrants named in full on the lottery's entrant list before the rest are
#: summarized. The list is a field rather than the description so it sits
#: below the pot, and a field's value is capped at 1,024 characters -- a
#: quarter of what a description allows. A mention is up to 23 of them plus a
#: newline, so 40 names and the "and N more" line fit with room to spare.
#: ``tests/test_lottery.py`` pins that, because overrunning it drops the whole
#: embed rather than truncating the list.
_LOTTERY_ENTRANTS_SHOWN = 40


def lottery_embed(
    entrants: Sequence[int],
    state: LotteryState,
    ticket_price: int,
    viewer_id: int,
    timezone: str,
) -> discord.Embed:
    """Build the embed ``/lottery info`` posts: the draw, and everyone in it.

    The entrant list and the pot summary are one embed rather than two commands
    because they answer the same question -- whether this draw is worth
    entering -- and a separate list command only made a member ask twice.

    Every entrant holds exactly one entry, so the list is flat rather than a
    ranking: the order carries no meaning and nobody's odds differ.

    Args:
        entrants: The members entered, as user IDs.
        state: The draw they are entered in.
        ticket_price: What entering costs, quoted for members not yet in.
        viewer_id: Who asked, so their own standing can be called out.
        timezone: IANA timezone for the embed timestamp.

    Returns:
        A populated embed, or one saying the draw is still empty.
    """
    embed = discord.Embed(
        title=f"Lottery draw #{state.draw}",
        color=BRAND_COLOR,
        timestamp=now(timezone),
    )
    embed.add_field(name="Pot", value=money(state.pot), inline=True)
    embed.add_field(name="Entrants", value=f"{len(entrants):,}", inline=True)
    embed.add_field(name="Ticket", value=money(ticket_price), inline=True)

    if not entrants:
        embed.add_field(
            name="In this draw",
            value="Nobody yet. Enter first and the pot is yours alone.",
            inline=False,
        )
        embed.set_footer(text="Enter with /lottery enter.")
        return embed

    entered = viewer_id in entrants
    shown = [
        f"<@{user_id}>{' (you)' if user_id == viewer_id else ''}"
        for user_id in entrants[:_LOTTERY_ENTRANTS_SHOWN]
    ]
    hidden = len(entrants) - _LOTTERY_ENTRANTS_SHOWN
    if hidden > 0:
        shown.append(f"...and {hidden:,} more")
    embed.add_field(name="In this draw", value="\n".join(shown), inline=False)

    # Entering adds one more name to the draw, so a member who is not in it yet
    # is quoted the odds they would actually get rather than today's.
    embed.add_field(
        name="You",
        value=(
            f"Entered. Your odds are 1 in {len(entrants):,}."
            if entered
            else f"Not entered. Entering now would give you 1 in {len(entrants) + 1:,}."
        ),
        inline=False,
    )
    embed.set_footer(text="One entry each. Everyone entered has the same chance.")
    return embed


def error_embed(message: str) -> discord.Embed:
    """Build the embed used for refusals and unexpected failures."""
    return discord.Embed(description=message, color=ERROR_COLOR)


def hand(cards: Sequence[Card]) -> str:
    """Render a hand of cards as ``A♠ 10♥``."""
    return " ".join(str(card) for card in cards)


#: What a game's Result field says when its account was reset mid-round.
VOIDED_LINE: Final = "Your account was reset during this round, so it paid nothing."


def mark_voided(embed: discord.Embed) -> discord.Embed:
    """Replace a finished game's Result field with :data:`VOIDED_LINE`.

    Shared by every one-player game, because each one decides its result line
    from the game alone and would otherwise announce a payout that never landed.

    Args:
        embed: A finished game's embed.

    Returns:
        The same embed, edited.
    """
    embed.color = ERROR_COLOR
    for index, field in enumerate(embed.fields):
        if field.name == "Result":
            embed.set_field_at(index, name="Result", value=VOIDED_LINE, inline=False)
            return embed
    return embed.add_field(name="Result", value=VOIDED_LINE, inline=False)


def blackjack_result_line(game: blackjack.Game) -> str:
    """Describe how a finished hand ended, and what it paid.

    Args:
        game: A finished hand.

    Returns:
        One line for the embed footer field.

    Raises:
        ValueError: If the hand has not finished.
    """
    if game.outcome is None:
        msg = "the hand is still in play"
        raise ValueError(msg)

    won = blackjack.payout(game.stake, game.outcome)
    match game.outcome:
        case blackjack.Outcome.PLAYER_BLACKJACK:
            return f"**Blackjack!** You win {money(won)}"
        case blackjack.Outcome.DEALER_BUST:
            return f"Dealer busts. You win {money(won)}"
        case blackjack.Outcome.PLAYER_WINS:
            return f"You win {money(won)}"
        case blackjack.Outcome.PUSH:
            return f"Push. Your {money(game.stake)} is returned."
        case blackjack.Outcome.PLAYER_BUST:
            return f"Bust. You lose {money(game.stake)}"
        case _:
            return f"Dealer wins. You lose {money(game.stake)}"


def blackjack_embed(game: blackjack.Game, user: discord.abc.User, timezone: str) -> discord.Embed:
    """Build the embed for a hand of blackjack.

    The dealer's second card stays face down until the hand is decided, so the
    embed is safe to post while the player is still choosing.

    Args:
        game: The hand, finished or in play.
        user: The player.
        timezone: IANA timezone for the embed timestamp.

    Returns:
        A populated embed.
    """
    finished = game.finished
    if finished:
        colour = ERROR_COLOR if game.outcome is not None and game.outcome.is_loss else BRAND_COLOR
    else:
        colour = BRAND_COLOR

    embed = discord.Embed(
        title=f"Blackjack - {user.display_name}",
        color=colour,
        timestamp=now(timezone),
    )

    if finished:
        dealer_line = f"{hand(game.dealer)}  (**{game.dealer_value}**)"
    else:
        # Only the upcard is public while the player is still deciding.
        dealer_line = f"{game.dealer_upcard} ??"
    embed.add_field(name="Dealer", value=dealer_line, inline=False)

    player_line = f"{hand(game.player)}  (**{game.player_value}**)"
    if not finished and blackjack.is_soft(game.player):
        player_line += "  *soft*"
    embed.add_field(name="You", value=player_line, inline=False)

    stake_label = "Stake (doubled)" if game.doubled else "Stake"
    embed.add_field(name=stake_label, value=money(game.stake), inline=True)

    if finished:
        embed.add_field(name="Result", value=blackjack_result_line(game), inline=False)
    else:
        embed.set_footer(text="Hit, stand, or double down.")
    return embed


def crash_result_line(
    game: crash.Game, *, elapsed: float, cashed_out_multiplier: float | None
) -> str:
    """Describe how a round of crash ended, or its live state if it hasn't.

    Args:
        game: The round.
        elapsed: Seconds since the round started.
        cashed_out_multiplier: The multiplier the player locked in, or
            ``None`` if they have not cashed out.

    Returns:
        One line for the embed's result field, or a prompt if still live.
    """
    if cashed_out_multiplier is not None:
        won = crash.payout(game.stake, cashed_out_multiplier)
        return f"Cashed out at **{cashed_out_multiplier:.2f}x**. You win {money(won)}"
    if crash.has_crashed(game, elapsed):
        return f"**Crashed at {game.crash_point:.2f}x!** You lose {money(game.stake)}"
    return "Cash out before it crashes!"


def crash_embed(
    game: crash.Game,
    user: discord.abc.User,
    timezone: str,
    *,
    elapsed: float,
    cashed_out_multiplier: float | None,
) -> discord.Embed:
    """Build the embed for a round of crash, live or decided.

    Args:
        game: The round.
        user: The player.
        timezone: IANA timezone for the embed timestamp.
        elapsed: Seconds since the round started.
        cashed_out_multiplier: The multiplier the player locked in, or
            ``None`` if they have not cashed out.

    Returns:
        A populated embed.
    """
    busted = crash.has_crashed(game, elapsed)
    finished = cashed_out_multiplier is not None or busted
    colour = ERROR_COLOR if finished and cashed_out_multiplier is None else BRAND_COLOR

    embed = discord.Embed(
        title=f"Crash - {user.display_name}",
        color=colour,
        timestamp=now(timezone),
    )
    embed.add_field(
        name="Multiplier", value=f"{crash.current_multiplier(game, elapsed):.2f}x", inline=True
    )
    embed.add_field(name="Stake", value=money(game.stake), inline=True)

    if finished:
        embed.add_field(
            name="Result",
            value=crash_result_line(
                game, elapsed=elapsed, cashed_out_multiplier=cashed_out_multiplier
            ),
            inline=False,
        )
    else:
        embed.set_footer(text="Cash out before it crashes.")
    return embed


#: What a mines tile shows for each state. A live board keeps its mines hidden
#: behind the same blank the untouched tiles use, so nothing leaks from the
#: labels; a settled one turns them face up.
_MINES_LABELS: Final = {
    mines.HIDDEN: "\N{ZERO WIDTH SPACE}",
    mines.SAFE: "\N{GEM STONE}",
    mines.BUSTED: "\N{COLLISION SYMBOL}",
    mines.MINE: "\N{BOMB}",
}

#: What a mines tile looks like for each state. The mine that ended the round
#: is the only red one, so a lost board says at a glance which press did it.
_MINES_STYLES: Final = {
    mines.HIDDEN: discord.ButtonStyle.secondary,
    mines.SAFE: discord.ButtonStyle.success,
    mines.BUSTED: discord.ButtonStyle.danger,
    mines.MINE: discord.ButtonStyle.secondary,
}


def mines_label(state: str) -> str:
    """Return the label a mines tile shows for ``state``."""
    return _MINES_LABELS[state]


def mines_style(state: str) -> discord.ButtonStyle:
    """Return the style a mines tile takes for ``state``."""
    return _MINES_STYLES[state]


def mines_result_line(game: mines.Game, *, cashed_out_multiplier: float | None) -> str:
    """Describe how a round of mines ended, or prompt if it hasn't.

    Args:
        game: The round.
        cashed_out_multiplier: The multiplier the player locked in, or ``None``
            if they have not cashed out.

    Returns:
        One line for the embed's result field, or a prompt if still live.
    """
    if game.busted:
        return f"**Boom.** You lose {money(game.stake)}"
    if cashed_out_multiplier is not None:
        won = mines.payout(game.stake, cashed_out_multiplier)
        if not game.revealed:
            return f"Round abandoned. Your {money(won)} is back."
        return f"Cashed out at **{cashed_out_multiplier:.2f}x**. You win {money(won)}"
    return f"Next tile pays **{game.next_multiplier:.2f}x**"


def mines_embed(
    game: mines.Game,
    user: discord.abc.User,
    timezone: str,
    *,
    cashed_out_multiplier: float | None,
) -> discord.Embed:
    """Build the embed for a round of mines, live or decided.

    Args:
        game: The round.
        user: The player.
        timezone: IANA timezone for the embed timestamp.
        cashed_out_multiplier: The multiplier the player locked in, or ``None``
            if they have not cashed out.

    Returns:
        A populated embed.
    """
    finished = game.busted or cashed_out_multiplier is not None
    colour = ERROR_COLOR if game.busted else BRAND_COLOR

    embed = discord.Embed(
        title=f"Mines - {user.display_name}",
        color=colour,
        timestamp=now(timezone),
    )
    banked = cashed_out_multiplier if cashed_out_multiplier is not None else game.multiplier
    embed.add_field(name="Multiplier", value=f"{banked:.2f}x", inline=True)
    embed.add_field(name="Stake", value=money(game.stake), inline=True)
    embed.add_field(name="Mines", value=f"{game.mine_count} of {mines.TILES}", inline=True)
    embed.add_field(
        name="Result",
        value=mines_result_line(game, cashed_out_multiplier=cashed_out_multiplier),
        inline=False,
    )
    if not finished:
        embed.set_footer(text="Turn over a tile, or cash out while you are ahead.")
    return embed


#: Entrants listed in full on a jackpot embed before the rest are summarized.
_JACKPOT_ENTRANTS_SHOWN = 15


def jackpot_entrants(state: JackpotState) -> str:
    """Render a jackpot round's entrants, each with the odds their ante bought.

    Args:
        state: The round to render.

    Returns:
        One line per entrant, or a prompt when nobody has anted yet.
    """
    if not state.entries:
        return "Nobody has anted yet."

    pot = state.pot
    lines = [
        f"<@{entry.user_id}> - {money(entry.amount)} ({jackpot.win_chance(entry.amount, pot):.0%})"
        for entry in state.entries[:_JACKPOT_ENTRANTS_SHOWN]
    ]
    hidden = len(state.entries) - _JACKPOT_ENTRANTS_SHOWN
    if hidden > 0:
        lines.append(f"...and {hidden:,} more")
    return "\n".join(lines)


def jackpot_result_line(
    state: JackpotState, *, winner_id: int | None, paid: int, refunded: bool
) -> str:
    """Describe how a jackpot round ended.

    Args:
        state: The round as it stood when it closed.
        winner_id: The member who took the pot, or ``None`` if nobody did.
        paid: Dollars paid to the winner, after the house's cut.
        refunded: Whether every ante was handed back instead.

    Returns:
        One line for the embed's result field.
    """
    if refunded:
        return "Not enough entrants, so nothing was drawn. Every ante was returned in full."
    if winner_id is None:  # pragma: no cover - a decided round always has one
        return "Nobody entered."
    return f"<@{winner_id}> wins {money(paid)} from a pot of {money(state.pot)}!"


def jackpot_embed(
    state: JackpotState,
    timezone: str,
    *,
    ante: int,
    seconds_left: float,
    winner_id: int | None = None,
    paid: int = 0,
    refunded: bool = False,
    finished: bool = False,
) -> discord.Embed:
    """Build the embed for a jackpot round, live or decided.

    Args:
        state: The round, as last read.
        timezone: IANA timezone for the embed timestamp.
        ante: The opening ante, which is what the Join button costs.
        seconds_left: Seconds until the round closes.
        winner_id: The member who took the pot, once decided.
        paid: Dollars paid to the winner, after the house's cut.
        refunded: Whether the round closed too small to draw and was refunded.
        finished: Whether the round has closed.

    Returns:
        A populated embed.
    """
    colour = ERROR_COLOR if refunded else BRAND_COLOR
    embed = discord.Embed(
        title=f"Jackpot round #{state.round_number}",
        color=colour,
        timestamp=now(timezone),
    )
    embed.add_field(name="Pot", value=money(state.pot), inline=True)
    embed.add_field(name="Entrants", value=f"{state.entrants:,}", inline=True)
    if not finished:
        embed.add_field(name="Closes in", value=f"{max(0, round(seconds_left))}s", inline=True)

    embed.add_field(name="In the pot", value=jackpot_entrants(state), inline=False)

    if finished:
        embed.add_field(
            name="Result",
            value=jackpot_result_line(state, winner_id=winner_id, paid=paid, refunded=refunded),
            inline=False,
        )
    else:
        embed.set_footer(
            text=(
                f"Join antes {money(ante)}. A bigger ante is a bigger share of the "
                f"pot and better odds with it."
            )
        )
    return embed


def derby_card(race: derby.Race) -> str:
    """List the field with its odds, one runner a line."""
    return "\n".join(
        f"`{lane}` **{runner.name}** pays {runner.odds:.2f}x"
        for lane, runner in enumerate(race.runners, start=1)
    )


def derby_track(race: derby.Race, elapsed: float) -> str:
    """Draw the running of a race. The horse emoji faces left, so the line is on the left."""
    lines = []
    for lane, runner in enumerate(race.runners):
        ahead = round((1 - race.position(lane, elapsed)) * _TRACK_LENGTH)
        track = "·" * ahead + "🐎" + "·" * (_TRACK_LENGTH - ahead)
        lines.append(f"🏁`{track}` {lane + 1}. {runner.name}")
    return "\n".join(lines)


#: How many characters long a lane is drawn in Discord.
_TRACK_LENGTH: Final = 18


def derby_embed(
    race: derby.Race,
    bets: Sequence[tuple[discord.abc.User, int, int, int | None]],
    timezone: str,
    *,
    stake: int,
    seconds_left: float,
    elapsed: float,
    finished: bool,
) -> discord.Embed:
    """Build the embed for a Derby race: the card, the running, or the result.

    Args:
        race: The race.
        bets: ``(member, lane, stake, paid)`` for each bet.
        timezone: IANA timezone for the embed timestamp.
        stake: What the message's buttons bet.
        seconds_left: Seconds until betting closes.
        elapsed: Seconds since the gates opened.
        finished: Whether the race is over and paid.
    """
    embed = discord.Embed(title="Flyx Derby", color=BRAND_COLOR, timestamp=now(timezone))
    if race.winner is None:
        embed.description = derby_card(race)
        if finished:
            embed.add_field(name="Result", value="Nobody placed a bet, so the race was called off.")
        else:
            embed.add_field(name="Gates open in", value=f"{max(0, round(seconds_left))}s")
            embed.set_footer(
                text=f"Press a runner to put {money(stake)} on it, or use /derby to bet another "
                "amount. One bet each."
            )
    else:
        embed.description = derby_track(race, elapsed)
    lines = []
    for player, lane, amount, paid in bets:
        line = f"{player.mention}: {money(amount)} on {race.runners[lane].name}"
        if paid is not None:
            line += f", won **{money(paid)}**" if paid else ", lost"
        lines.append(line)
    if lines:
        embed.add_field(name="Bets", value=_clip(lines), inline=False)
    if finished and race.winner is not None:
        runner = race.runners[race.winner]
        embed.add_field(
            name="Result", value=f"**{runner.name}** wins at {runner.odds:.2f}x.", inline=False
        )
    return embed


def _clip(lines: Sequence[str], limit: int = 15) -> str:
    """Join lines, keeping a crowd inside Discord's 1,024 characters a field."""
    shown = "\n".join(lines[:limit])
    return shown if len(lines) <= limit else f"{shown}\nand {len(lines) - limit} more"


def heist_rooms(game: heist.Game) -> str:
    """Draw how far a crew has got, one room a line."""
    lines = []
    for number, room in enumerate(heist.ROOMS):
        if number < len(game.path):
            lines.append(f"✅ {room} ({game.path[number]})")
        elif number == len(game.path) and game.tripped is not None:
            lines.append(f"🚨 {room} ({game.tripped})")
        else:
            lines.append(f"🔒 {room}")
    return "\n".join(lines)


def heist_embed(
    game: heist.Game,
    crew: Sequence[tuple[discord.abc.User, int, int | None]],
    timezone: str,
    *,
    stake: int,
    seconds_left: float,
    lobby: bool,
) -> discord.Embed:
    """Build the embed for a heist: gathering, inside, or over.

    Args:
        game: The heist.
        crew: ``(member, stake, paid)`` for everyone who joined.
        timezone: IANA timezone for the embed timestamp.
        stake: What the message's Join button costs.
        seconds_left: Seconds until the crew goes in, or must have picked.
        lobby: Whether the crew is still gathering.
    """
    colour = ERROR_COLOR if game.tripped is not None else BRAND_COLOR
    embed = discord.Embed(title="The Heist", color=colour, timestamp=now(timezone))
    embed.description = heist_rooms(game)
    lines = []
    for player, amount, paid in crew:
        line = f"{player.mention}: {money(amount)}"
        if paid is not None:
            line += f", walked out with **{money(paid)}**" if paid else ", caught"
        elif player.id in game.votes:
            line += ", ready"
        lines.append(line)
    embed.add_field(name=f"Crew ({len(crew)}/{heist.MAX_CREW})", value=_clip(lines) or "Nobody yet")
    if game.tripped is not None:
        embed.add_field(
            name="Result",
            value="The alarm went off. Everyone still inside lost their stake.",
            inline=False,
        )
    elif game.cracked:
        embed.add_field(
            name="Result", value=f"The vault is open at **{game.multiplier:.2f}x**.", inline=False
        )
    elif game.finished:
        embed.add_field(name="Result", value="Everyone walked out.", inline=False)
    elif lobby:
        embed.add_field(name="Goes in", value=f"in {max(0, round(seconds_left))}s")
        embed.set_footer(text=f"Join stakes {money(stake)}. Use /heist to stake another amount.")
    else:
        room = heist.ROOMS[len(game.path)]
        if game.path:
            embed.add_field(name="Walk out now for", value=f"{game.multiplier:.2f}x")
        embed.add_field(name=f"Next: {room}", value=f"{max(0, round(seconds_left))}s to pick")
        routes = ", ".join(
            f"{route} works {chance}% and pays {100 / chance:.2f}x more"
            for route, chance in heist.ROUTES.items()
        )
        embed.set_footer(
            text=f"{routes[0].upper()}{routes[1:]}. The crew takes the most votes. "
            + ("Not picking walks you out." if game.path else "Nobody can leave before room one.")
        )
    return embed


def match_challenge_embed(
    title: str,
    challenger: discord.abc.User,
    challenged: discord.abc.User | None,
    bet: int,
    timezone: str,
    *,
    winner_takes: int,
    lapses_in: float,
) -> discord.Embed:
    """Build the embed offering a head-to-head match, before either stake is taken.

    Shared by every head-to-head game, so it takes what the winner stands to
    take rather than working it out from one game's cut.

    Args:
        title: What to call the game.
        challenger: The member who called it.
        challenged: The member being challenged, or ``None`` when the offer is
            open to whoever takes it first.
        bet: Dollars each of them stakes.
        timezone: IANA timezone for the embed timestamp.
        winner_takes: What the winner will be paid.
        lapses_in: Seconds before an unanswered challenge withdraws itself.

    Returns:
        A populated embed.
    """
    takings = f"Winner takes **{money(winner_takes)}**."
    if challenged is None:
        description = (
            f"{challenger.mention} is looking for a game at **{money(bet)}** a side.\n\n"
            f"Anyone can accept. {takings}"
        )
    else:
        description = (
            f"{challenger.mention} challenges {challenged.mention} for "
            f"**{money(bet)}** each.\n\n{takings}"
        )

    embed = discord.Embed(
        title=f"{title} challenge",
        description=description,
        color=BRAND_COLOR,
        timestamp=now(timezone),
    )
    embed.set_footer(
        text=(
            "Nothing is staked until the challenge is accepted. It lapses in "
            f"{round(lapses_in)} seconds."
        )
    )
    return embed


#: What a button shows for each mark. An empty square carries a zero-width
#: space, because Discord will not take a button with no label at all.
_TICTACTOE_LABELS: Final = {
    tictactoe.EMPTY: "\N{ZERO WIDTH SPACE}",
    tictactoe.FIRST: "X",
    tictactoe.SECOND: "O",
}

#: What a button looks like for each mark, and for the line that won.
_TICTACTOE_STYLES: Final = {
    tictactoe.EMPTY: discord.ButtonStyle.secondary,
    tictactoe.FIRST: discord.ButtonStyle.danger,
    tictactoe.SECOND: discord.ButtonStyle.primary,
}


def tictactoe_label(mark: int) -> str:
    """Return the label a square's button shows."""
    return _TICTACTOE_LABELS[mark]


def tictactoe_style(mark: int, *, won: bool) -> discord.ButtonStyle:
    """Return the style a square's button takes.

    Args:
        mark: What occupies the square.
        won: Whether the square is part of the line that won the board.

    Returns:
        The button style. A winning line turns green, so the three squares
        that decided the board are obvious without reading them.
    """
    if won:
        return discord.ButtonStyle.success
    return _TICTACTOE_STYLES[mark]


def tictactoe_result_line(
    players: Sequence[discord.abc.User],
    *,
    winner: discord.abc.User | None,
    forfeited: bool,
    voided: bool,
    paid: int,
    bet: int,
    boards: int,
) -> str:
    """Describe how a match ended.

    Args:
        players: Both players.
        winner: The member who won, or ``None`` for a called-off match.
        forfeited: Whether the loser resigned or ran out of time.
        voided: Whether the match was called off by a purge.
        paid: Dollars paid to the winner.
        bet: What each player staked.
        boards: How many boards were played.

    Returns:
        One line for the embed's result field.
    """
    if voided:
        return f"The match was called off. Both stakes of {money(bet)} were returned."
    if winner is None:
        return (
            f"All {boards} boards were drawn, so nobody won. "
            f"Both stakes of {money(bet)} were returned."
        )
    loser = next((player for player in players if player.id != winner.id), None)
    how = f"{loser.mention} forfeits. " if forfeited and loser is not None else ""
    return f"{how}{winner.mention} wins {money(paid)}!"


def tictactoe_embed(
    players: Sequence[discord.abc.User],
    timezone: str,
    *,
    bet: int,
    board_number: int,
    to_move: discord.abc.User | None,
    winner: discord.abc.User | None = None,
    forfeited: bool = False,
    voided: bool = False,
    drawn: bool = False,
    paid: int = 0,
) -> discord.Embed:
    """Build the embed for a tic-tac-toe match, live or decided.

    There is deliberately no picture of the board here: the buttons are the
    board, so drawing it twice would only give the two a chance to disagree.

    Args:
        players: Both players, the one to move first on this board first.
        timezone: IANA timezone for the embed timestamp.
        bet: What each player staked.
        board_number: Which board of the match is being played.
        to_move: The player whose turn it is, or ``None`` once decided.
        winner: The member who won, once decided.
        forfeited: Whether the loser resigned or timed out.
        voided: Whether the match was called off and both stakes returned.
        drawn: Whether every board was drawn.
        paid: Dollars paid to the winner.

    Returns:
        A populated embed.
    """
    finished = winner is not None or drawn or voided
    colour = ERROR_COLOR if voided or drawn else BRAND_COLOR

    embed = discord.Embed(
        title="Tic-tac-toe",
        color=colour,
        timestamp=now(timezone),
    )
    embed.add_field(
        name="Players",
        value="\n".join(
            f"{tictactoe_label(mark)} {player.mention}"
            for mark, player in zip((tictactoe.FIRST, tictactoe.SECOND), players, strict=False)
        ),
        inline=True,
    )
    embed.add_field(name="Stake", value=f"{money(bet)} each", inline=True)
    embed.add_field(
        name="Board", value=f"{board_number} of {tictactoe.BOARDS_PER_MATCH}", inline=True
    )

    if finished:
        embed.add_field(
            name="Result",
            value=tictactoe_result_line(
                players,
                winner=winner,
                forfeited=forfeited,
                voided=voided,
                paid=paid,
                bet=bet,
                boards=board_number,
            ),
            inline=False,
        )
    elif to_move is not None:
        embed.add_field(name="To move", value=to_move.mention, inline=False)
        footer = "Take a square."
        if board_number > 1:
            footer = "That board was drawn. New board, and the first move swaps."
        embed.set_footer(text=footer)
    return embed


def _tournament_line(rank: int, entry: TournamentEntry) -> str:
    """One row of the standings, marking an entrant who cannot win yet."""
    unqualified = "" if entry.qualified else " *(not qualified)*"
    return f"{rank}. {signed_money(entry.net)} - <@{entry.user_id}>{unqualified}"


def tournament_embed(
    *,
    pot: int,
    entrants: int,
    leaders: Sequence[TournamentEntry],
    ends_at: datetime,
    you: TournamentEntry | None,
    last: TournamentResult | None,
    timezone: str,
) -> discord.Embed:
    """Build the embed showing this week's tournament.

    Args:
        pot: Every fee paid into this week.
        entrants: How many members have joined.
        leaders: The top of the standings, best first.
        ends_at: When the week settles.
        you: The asking member's own standing, or ``None`` if they are not in.
        last: How the previous week was settled, if one has been.
        timezone: IANA timezone for the embed timestamp.

    Returns:
        A populated embed.
    """
    standings = "\n".join(
        _tournament_line(rank, entry) for rank, entry in enumerate(leaders, start=1)
    )
    embed = discord.Embed(
        title="Weekly tournament",
        description=(
            f"Best net result at the house's games this week takes "
            f"**{money(tournament.payout(pot))}**. Settles <t:{int(ends_at.timestamp())}:R>.\n\n"
            f"{standings or 'Nobody has joined this week yet.'}"
        ),
        color=BRAND_COLOR,
        timestamp=now(timezone),
    )
    embed.add_field(name="Pot", value=f"{money(pot)} from {entrants:,} entrants")
    if you is None:
        embed.add_field(
            name="You", value=f"Not in. `/tournament join` costs {money(tournament.ENTRY_FEE)}."
        )
    else:
        still = max(tournament.MIN_WAGERED - you.wagered, 0)
        status = "qualified" if you.qualified else f"stake {money(still)} more to qualify"
        embed.add_field(name="You", value=f"{signed_money(you.net)}, {status}")
    if last is not None:
        embed.add_field(name=f"Last week ({last.week})", value=tournament_result_line(last))
    return embed


def tournament_result_line(result: TournamentResult) -> str:
    """Describe how a week was settled, in one line."""
    if result.winner_id is None:
        return f"Refunded: fewer than {tournament.MIN_ENTRANTS} entrants qualified."
    return f"<@{result.winner_id}> took {money(result.paid)} from {result.entrants:,} entrants."


def tournament_result_embed(result: TournamentResult, timezone: str) -> discord.Embed:
    """Build the embed announcing a settled week."""
    return discord.Embed(
        title=f"Weekly tournament {result.week}",
        description=tournament_result_line(result),
        color=BRAND_COLOR,
        timestamp=now(timezone),
    )
