"""Achievements: badges a member earns by reaching a milestone.

Like the other rules modules, this imports nothing from ``discord``.

**Every achievement is one number reaching one goal.** The numbers are a
member's lifetime career stats (kept in the ``career`` table as they play) and
their account as it stands, so the catalogue below is pure data and
:func:`earned` is the only rule. A new badge is a row here, plus a counter in
the database if it needs one nobody keeps yet.

**They pay nothing, and that is load-bearing.** Several are farmable -- a pair
of alts can play tic-tac-toe to hand each other Duelist -- which is harmless
only because a badge is worth nothing. One that paid would be a faucet whose
rate is set by how easy its milestone is to farm.

**A secret badge is secret on the server.** The catalogue marks it, and
whatever shows a member their unearned badges must leave out what it is called
and what earns it, rather than ask a page to hide them.

**They are kept for good.** A self-reset keeps the badges and the career stats
behind them, the same way it keeps the ``resets`` row; only a purge, the staff
path, clears them.

Beside the badges, a member holds a :class:`Trophy` for every season they
finished. Those are read from the final standings rather than awarded, so
there is nothing to keep in step.
"""

from __future__ import annotations

import datetime
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from flyconomy import economy


@dataclass(frozen=True, slots=True)
class Achievement:
    """One badge.

    Attributes:
        key: Stable id, stored against the member. Never rename one.
        emoji: How it shows on ``/balance``.
        name: Its title.
        description: What earns it, as the dashboard shows it.
        stat: The number it watches. See :func:`earned` for where they come from.
        goal: The value ``stat`` must reach.
        secret: Whether it stays unnamed until it is earned.
    """

    key: str
    emoji: str
    name: str
    description: str
    stat: str
    goal: int
    secret: bool = False


#: Every achievement, in the order ``/balance`` and the dashboard show them.
ALL: Final[tuple[Achievement, ...]] = (
    # Against the house.
    Achievement("first_bet", "🎲", "First Bet", "Settle a bet against the house.", "plays", 1),
    Achievement("regular", "🎰", "Regular", "Settle 100 bets against the house.", "plays", 100),
    Achievement(
        "legend", "👑", "Casino Legend", "Settle 1,000 bets against the house.", "plays", 1_000
    ),
    Achievement(
        "high_roller",
        "💵",
        "High Roller",
        "Stake $1,000,000 in total at the house's games.",
        "wagered",
        1_000_000,
    ),
    Achievement(
        "whale",
        "🐋",
        "Whale",
        "Stake $100,000,000 in total at the house's games.",
        "wagered",
        100_000_000,
    ),
    Achievement(
        "big_win", "💥", "Big Win", "Win back 10x your stake on one bet.", "best_multiple", 10
    ),
    Achievement(
        "moonshot", "🚀", "Moonshot", "Win back 50x your stake on one bet.", "best_multiple", 50
    ),
    Achievement(
        "score", "💎", "The Score", "Profit $1,000,000 on one bet.", "best_profit", 1_000_000
    ),
    Achievement(
        "centurion", "💯", "Centurion", "Win back 100x your stake on one bet.", "best_multiple", 100
    ),
    Achievement("natural", "🃏", "Natural", "Be dealt a blackjack.", "naturals", 1),
    # The track and the vault.
    Achievement("winners_circle", "🏇", "Winner's Circle", "Back a Derby winner.", "derby_wins", 1),
    Achievement("tipster", "📰", "Tipster", "Back 25 Derby winners.", "derby_wins", 25),
    Achievement(
        "outsider",
        "🌠",
        "Rank Outsider",
        "Back a Derby winner with the longest odds on the card.",
        "derby_longshots",
        1,
    ),
    Achievement("getaway", "🚐", "Clean Getaway", "Walk out of a heist paid.", "getaways", 1),
    Achievement("vault", "🧨", "Vault Breaker", "Crack the vault in a heist.", "vaults", 1),
    Achievement(
        "crew_job",
        "🕶️",
        "Crew Job",
        "Crack the vault with four or more of you still inside.",
        "crew_vaults",
        1,
    ),
    # Against each other.
    Achievement("pickpocket", "🦹", "Pickpocket", "Rob someone successfully.", "robberies", 1),
    Achievement("kingpin", "🏴‍☠️", "Kingpin", "Rob 25 people successfully.", "robberies", 25),
    Achievement(
        "most_wanted", "🚨", "Most Wanted", "Rob 100 people successfully.", "robberies", 100
    ),
    Achievement("bounty_hunter", "🎯", "Bounty Hunter", "Collect a bounty.", "bounties", 1),
    Achievement(
        "safecracker",
        "🔓",
        "Safecracker",
        "Rob a wallet at the top security level.",
        "cracked",
        economy.MAX_SECURITY_LEVEL,
    ),
    Achievement("duelist", "⚔️", "Duelist", "Win a tic-tac-toe match.", "match_wins", 1),
    Achievement("grandmaster", "♟️", "Grandmaster", "Win 25 tic-tac-toe matches.", "match_wins", 25),
    # Pots.
    Achievement("lucky_ticket", "🎟️", "Lucky Ticket", "Win the lottery.", "lottery_wins", 1),
    Achievement("pot_luck", "🎉", "Pot Luck", "Win a jackpot round.", "jackpot_wins", 1),
    Achievement("champion", "🏆", "Champion", "Win the weekly tournament.", "tournament_wins", 1),
    Achievement(
        "dynasty", "🏛️", "Dynasty", "Win the weekly tournament 5 times.", "tournament_wins", 5
    ),
    Achievement("finders_keepers", "📦", "Finders Keepers", "Grab a supply drop.", "drops", 1),
    # What you own right now.
    Achievement("prospector", "⛏️", "Prospector", "Own a Flyxcoin miner.", "miner", 1),
    Achievement(
        "magnate",
        "🏭",
        "Mining Magnate",
        "Upgrade your miner to the top level.",
        "miner",
        economy.MAX_MINER_LEVEL,
    ),
    Achievement(
        "fort_knox",
        "🛡️",
        "Fort Knox",
        "Upgrade your wallet security to the top level.",
        "security",
        economy.MAX_SECURITY_LEVEL,
    ),
    Achievement("hodler", "🪙", "Hodler", "Hold 100 Flyxcoin at once.", "crypto", 100),
    Achievement("dragon", "🐉", "Dragon's Hoard", "Hold 1,000 Flyxcoin at once.", "crypto", 1_000),
    Achievement(
        "millionaire",
        "💰",
        "Millionaire",
        "Reach $1,000,000 in net worth.",
        "net_worth",
        1_000_000,
    ),
    Achievement(
        "billionaire",
        "🏦",
        "Billionaire",
        "Reach $1,000,000,000 in net worth.",
        "net_worth",
        1_000_000_000,
    ),
    # Seasons, read from the final standings.
    Achievement("podium", "🥉", "On the Podium", "Finish a season in the top three.", "podiums", 1),
    Achievement(
        "season_champion", "🥇", "Season Champion", "Finish a season in first.", "season_wins", 1
    ),
    Achievement("veteran", "🎖️", "Veteran", "Finish three seasons.", "seasons", 3),
    # Secret: unnamed until earned.
    Achievement(
        "new_year", "🎆", "First Light", "Bet on New Year's Day.", "new_year", 1, secret=True
    ),
    Achievement(
        "night_owl",
        "🦉",
        "Night Owl",
        "Bet between 3 and 4 in the morning.",
        "night_owl",
        1,
        secret=True,
    ),
    Achievement("leet", "👾", "Elite", "Bet exactly $1,337.", "leet", 1, secret=True),
    Achievement(
        "zero_hero",
        "🟢",
        "Zero Hero",
        "Win a roulette bet on a green pocket.",
        "zero_hero",
        1,
        secret=True,
    ),
    Achievement(
        "false_start",
        "🧯",
        "False Start",
        "Launch a crash that never left the ground.",
        "false_start",
        1,
        secret=True,
    ),
    Achievement(
        "butterfingers",
        "🧈",
        "Butterfingers",
        "Hit a mine on your first tile.",
        "butterfingers",
        1,
        secret=True,
    ),
    Achievement(
        "smash_and_grab",
        "🔊",
        "Smash and Grab",
        "Crack the vault going loud in every room.",
        "loud_vaults",
        1,
        secret=True,
    ),
)

BY_KEY: Final[dict[str, Achievement]] = {a.key: a for a in ALL}


def earned(values: Mapping[str, int]) -> list[Achievement]:
    """Return every achievement ``values`` has reached, in catalogue order.

    Args:
        values: A member's career stats (``plays``, ``wagered``,
            ``best_multiple``, ``best_profit``, ``robberies``, ``bounties``,
            ``cracked``, ``match_wins``, ``lottery_wins``, ``jackpot_wins``,
            ``tournament_wins``, ``drops``, and whatever a game reports for
            itself, such as ``derby_wins``) beside their account as it stands
            (``miner``, ``security``, ``crypto``, ``net_worth``) and the
            seasons they finished (``seasons``, ``podiums``, ``season_wins``). A missing
            stat counts as zero.

    Returns:
        The achievements reached, whether or not they were already awarded.
    """
    return [a for a in ALL if values.get(a.stat, 0) >= a.goal]


def best_multiple(staked: int, returned: int) -> int:
    """Return how many whole times over a bet paid back its stake.

    Whole times, rounded down, so a crash cashed out at 9.99x is not a 10x win.
    """
    return returned // staked if staked > 0 else 0


def bet_feats(staked: int, when: datetime.datetime) -> dict[str, int]:
    """Return the career counters a bet earns by its size and its moment alone.

    Args:
        staked: Everything staked on the bet.
        when: When it settled, in the bot's timezone.
    """
    return {
        "leet": int(staked == 1_337),
        "night_owl": int(when.hour == 3),
        "new_year": int((when.month, when.day) == (1, 1)),
    }


@dataclass(frozen=True, slots=True)
class Trophy:
    """Where a member finished a season.

    Attributes:
        season: The season's year.
        place: Their final rank by net worth, from 1.
        accounts: How many members were ranked.
        net_worth: What they finished with.
    """

    season: int
    place: int
    accounts: int
    net_worth: int

    @property
    def key(self) -> str:
        """How the trophy is named when it is worn as a title."""
        return f"season-{self.season}"

    @property
    def emoji(self) -> str:
        """A medal for the podium, and a ribbon for everyone else."""
        return {1: "🥇", 2: "🥈", 3: "🥉"}.get(self.place, "🎗️")

    @property
    def name(self) -> str:
        """What it says on it."""
        match self.place:
            case 1:
                return f"{self.season} Champion"
            case 2:
                return f"{self.season} Runner-up"
            case 3:
                return f"{self.season} Third Place"
            case _:
                return f"Class of {self.season}"
