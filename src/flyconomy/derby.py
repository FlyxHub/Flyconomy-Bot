"""Flyx Derby rules.

Like :mod:`flyconomy.crash`, this module imports nothing from ``discord``.

A race is six runners and one betting window. Anyone may back one runner at
the odds on the card, and everyone watches the same race. The house pays, so
this is a house game that happens to be watched together rather than a pot.

**Every runner carries the same edge.** A runner that wins ``c`` races in a
hundred returns ``95 / c`` times the stake, so backing any of them returns
exactly 95 cents on the dollar. The favourite and the outsider differ only in
how often they pay, never in how well, which is what stops the card having a
right answer.

The winner is drawn when betting closes and not a moment before, so there is
nothing to leak while a bet can still be placed.
"""

from __future__ import annotations

import itertools
import random
from dataclasses import dataclass
from typing import Final, Self

#: What every runner returns on average, in cents on the dollar staked.
RETURN_PERCENT: Final = 95

#: How often each runner on a card wins, in races out of a hundred. Shuffled
#: across the lanes for each race. Must sum to 100.
CHANCES: Final = (32, 24, 18, 13, 8, 5)

#: How long a race takes bets.
BETTING_SECONDS: Final = 40.0

#: How long a race takes to run once betting closes.
RACE_SECONDS: Final = 14.0

#: How many stretches a race is timed over. Purely how lively it looks.
SPLITS: Final = 12

#: The stable. Six of these are drawn for each race.
NAMES: Final = (
    "Midnight Margin",
    "Compound Interest",
    "Neon Mirage",
    "Tax Evader",
    "Diamond Hooves",
    "Paper Hands",
    "Loose Change",
    "Overdraft",
    "Skyline Drifter",
    "Lucky Thirteen",
    "Golden Parachute",
    "Second Mortgage",
    "Penny Stock",
    "Violet Hour",
)


@dataclass(frozen=True, slots=True)
class Runner:
    """One runner on the card.

    Attributes:
        name: What it is called.
        chance: How many races in a hundred it wins.
    """

    name: str
    chance: int

    @property
    def odds(self) -> float:
        """The stake multiplier a win returns, for display."""
        return RETURN_PERCENT / self.chance


@dataclass(slots=True)
class Race:
    """One race, from the card going up to the finish.

    Attributes:
        runners: The field, in lane order.
        winner: The winning lane, or ``None`` until betting has closed.
        splits: For each lane, how far round it is at the end of each stretch,
            from 0 at the gate to 1 at the line. Empty until the race is run.
    """

    runners: tuple[Runner, ...]
    winner: int | None = None
    splits: tuple[tuple[float, ...], ...] = ()

    @classmethod
    def card(cls, rng: random.Random) -> Self:
        """Draw up a field: six names, with the chances shuffled across the lanes."""
        names = rng.sample(NAMES, len(CHANCES))
        chances = rng.sample(CHANCES, len(CHANCES))
        return cls(tuple(Runner(n, c) for n, c in zip(names, chances, strict=True)))

    def run(self, rng: random.Random) -> int:
        """Decide the race. Call once, after betting has closed.

        The winner is drawn first, from the odds on the card, and the running
        of it is made up to fit. Drawing the running and seeing who won would
        make the odds whatever the animation happened to produce.

        Returns:
            The winning lane.
        """
        [self.winner] = rng.choices(
            range(len(self.runners)), weights=[r.chance for r in self.runners]
        )
        splits = []
        for lane in range(len(self.runners)):
            reach = 1.0 if lane == self.winner else rng.uniform(0.80, 0.97)
            strides = [rng.uniform(0.4, 1.6) for _ in range(SPLITS)]
            total = sum(strides)
            splits.append(tuple(round(reach * s / total, 4) for s in itertools.accumulate(strides)))
        self.splits = tuple(splits)
        return self.winner

    def position(self, lane: int, elapsed: float) -> float:
        """How far round ``lane`` is, ``elapsed`` seconds after the gates open."""
        if not self.splits:
            return 0.0
        marks = (0.0, *self.splits[lane])
        at = max(0.0, min(elapsed / RACE_SECONDS, 1.0)) * SPLITS
        stretch = min(int(at), SPLITS - 1)
        return marks[stretch] + (marks[stretch + 1] - marks[stretch]) * (at - stretch)

    def order(self) -> list[int]:
        """The lanes in finishing order, once the race is run."""
        return sorted(range(len(self.runners)), key=lambda lane: -self.splits[lane][-1])


def payout(stake: int, runner: Runner) -> int:
    """Return the dollars a winning bet on ``runner`` credits, stake included.

    Whole-number arithmetic, rounded down, so rounding only ever favours the house.
    """
    return stake * RETURN_PERCENT // runner.chance
