"""Heist rules.

Like :mod:`flyconomy.crash`, this module imports nothing from ``discord``.

A crew breaks into a vault five rooms deep. Everyone stakes their own money
against the house, and before each room everyone still inside either picks a
route or walks out with what they have. The crew takes the route most of them
picked. If the alarm goes off, everyone still inside loses their stake.

**Every decision is worth the same, which is what makes choosing safe.** A
route that works ``p`` times in a hundred multiplies the take by ``100 / p``,
so going through a room is an even bet on what is already in the bag, whichever
route it is and however many rooms are behind you. The house's cut comes off
once, on the way in. Any plan therefore returns :data:`RETURN_PERCENT`: walking
out early, seeing it through, always loud, or following the crew. That is the
same flat-edge property :mod:`flyconomy.mines` has, and for the same reason: a
player who chooses when to stop must not be able to find a better time to.

A bigger crew does not change the odds. It is other people to argue with about
the lasers, and nobody's share depends on anyone else's stake.
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Final, Literal

#: What every plan returns on average, in cents on the dollar staked.
RETURN_PERCENT: Final = 96

type Route = Literal["quiet", "loud"]

#: How often each route works, in tries out of a hundred.
ROUTES: Final[dict[Route, int]] = {"quiet": 80, "loud": 55}

#: The rooms, in the order a crew meets them.
ROOMS: Final = ("Front door", "Cameras", "Guard post", "Laser hall", "The vault")

#: The most members one crew may hold.
MAX_CREW: Final = 8

#: How long a crew has to gather before it goes in.
LOBBY_SECONDS: Final = 40.0

#: How long everyone has to pick at each room. Cut short once all have.
DECISION_SECONDS: Final = 20.0

#: How many must still be inside for a cracked vault to count as a crew job.
CREW_JOB: Final = 4


@dataclass(slots=True)
class Game:
    """One heist.

    Attributes:
        crew: Everyone who went in.
        inside: Everyone who has not walked out.
        path: The routes that have worked so far, one per room cleared.
        votes: What each member inside has picked for the next room.
        tripped: The route that set off the alarm, or ``None``.
    """

    crew: list[int] = field(default_factory=list)
    inside: list[int] = field(default_factory=list)
    path: list[Route] = field(default_factory=list)
    votes: dict[int, Route] = field(default_factory=dict)
    tripped: Route | None = None

    @property
    def finished(self) -> bool:
        """Whether there is nothing left to decide."""
        return self.tripped is not None or self.cracked or (bool(self.crew) and not self.inside)

    @property
    def cracked(self) -> bool:
        """Whether the crew got all the way to the money."""
        return len(self.path) == len(ROOMS)

    @property
    def multiplier(self) -> float:
        """What walking out now returns, for display."""
        return multiplier(self.path)

    def join(self, user_id: int) -> None:
        """Add a member to the crew."""
        self.crew.append(user_id)
        self.inside.append(user_id)

    def leave(self, user_id: int) -> None:
        """Walk a member out. The caller pays them."""
        self.inside.remove(user_id)
        self.votes.pop(user_id, None)

    def undecided(self) -> list[int]:
        """Everyone inside who has not picked a route for the next room."""
        return [user for user in self.inside if user not in self.votes]

    def chosen_route(self) -> Route:
        """The route the crew takes: the most votes, and quiet on a tie."""
        loud = sum(vote == "loud" for vote in self.votes.values())
        return "loud" if loud > len(self.votes) - loud else "quiet"

    def advance(self, rng: random.Random) -> bool:
        """Take the crew through the next room.

        Returns:
            Whether they got through. If not, :attr:`tripped` is set.
        """
        route = self.chosen_route()
        self.votes.clear()
        if rng.randrange(100) >= ROUTES[route]:
            self.tripped = route
            return False
        self.path.append(route)
        return True


def payout(stake: int, path: Sequence[Route]) -> int:
    """Return the dollars credited for walking out after clearing ``path``.

    Whole-number arithmetic, rounded down, so rounding only ever favours the house.
    """
    works: int = math.prod(ROUTES[route] for route in path)
    return int(stake * RETURN_PERCENT * 100 ** len(path) // (100 * works))


def multiplier(path: Sequence[Route]) -> float:
    """Return the multiplier :func:`payout` pays, for display."""
    return RETURN_PERCENT / 100 * math.prod(100 / ROUTES[route] for route in path)
