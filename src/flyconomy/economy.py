"""Pure economy rules.

This module holds every tunable number in the game and the pure functions that
act on them. It imports nothing from ``discord`` so the rules can be unit tested
without a gateway connection, and so that rebalancing the economy never requires
touching command-handling code.
"""

from __future__ import annotations

import datetime
import math
import random
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Literal

# --------------------------------------------------------------- currency ---

#: Price of one Flyxcoin, in dollars. Used for both buying and selling, and as
#: the multiplier that converts a Flyxcoin holding into net worth. Also the
#: anchor the random walk in :func:`next_flx_price` reverts toward.
FLX_PRICE: Final = 10_000

#: Bounds the live price random walk to, so a bad run of ticks can neither
#: collapse the price to nothing nor let it run away. The same kind of guard
#: as :data:`DAILY_PAYOUT_CAP` on the same kind of risk: something that could
#: otherwise compound.
FLX_PRICE_FLOOR: Final = FLX_PRICE // 2
FLX_PRICE_CEILING: Final = FLX_PRICE * 2

#: Largest single-tick move, as a percent of the price after mean reversion is
#: applied, in either direction. Applies while the market is calm; a run widens
#: it to :data:`FLX_RUN_VOLATILITY_PERCENT`.
FLX_VOLATILITY_PERCENT: Final = 3

#: Percent of the gap back to FLX_PRICE that each calm tick closes, before the
#: random shock is applied. Keeps the walk oscillating around the anchor
#: instead of drifting out to a bound and sitting there. Applies while the
#: price is inside :data:`FLX_CALM_BAND_PERCENT` of the anchor.
FLX_MEAN_REVERSION_PERCENT: Final = 5

#: How far the price may sit from :data:`FLX_PRICE` before a calm tick stops
#: pulling gently and starts hauling it home. The band a quiet market lives in:
#: $9,000 to $11,000.
FLX_CALM_BAND_PERCENT: Final = 10

#: The pull home on a calm tick *outside* that band, as a percent of the gap.
#:
#: This is what ends a run's aftermath. A run leaves the price around $18,000
#: and the gentle 5% took a median of 37 ticks -- three hours -- to give that
#: back, so the run's real shape was an hour of climbing followed by an
#: afternoon of sag, and a member who missed the run could still buy into the
#: decline. At 60% the price is home in about three ticks, so what a run leaves
#: behind is a spike rather than a slope.
#:
#: Deliberately a threshold rather than a ramp that grows with distance. A ramp
#: is the more natural-looking rule and it does not work: it is weakest exactly
#: where the last and slowest stretch of the journey is, so even a very steep
#: one still took seven ticks. This one is only ever felt on the way back from
#: a run -- a quiet market is inside the band about 99 ticks in 100 and never
#: touches it.
FLX_SNAPBACK_REVERSION_PERCENT: Final = 60

#: One in this many calm ticks starts a bull or bear run. At
#: :data:`FLX_TICK_MINUTES` that is about one run every two days.
FLX_RUN_ODDS: Final = 576

#: A run's *deadline* in ticks -- an hour and a half or so at five minutes a
#: tick, but rarely reached. A run normally ends by arriving at
#: :func:`flx_run_goal`, and this only catches the unlucky one in six that has
#: not got there in time. That is what it is for: without it every run would
#: pay exactly the same, and a run a member can price in advance is not a
#: gamble. Widening this band makes runs more uniform, not longer.
FLX_RUN_MIN_TICKS: Final = 16
FLX_RUN_MAX_TICKS: Final = 36

#: How far a run travels from :data:`FLX_PRICE` toward its bound before it
#: ends, as a percent of that distance -- $18,000 for a bull, $6,000 for a bear.
#:
#: This is what makes a run *arrive* somewhere. Nothing else does: the shock
#: bias points a run at an equilibrium near $100,000, so within the band the
#: price is still climbing hard (about +3% a tick at $18,000) and mean
#: reversion is nowhere near strong enough to turn it. Left to run on ticks
#: alone a run either stopped wherever its length ran out -- a median peak of
#: $15,800, only one in seven anywhere near the ceiling -- or sailed into
#: $20,000 and sat there, which one in eleven did.
#:
#: Set below 100 with room to spare, because ending *on* the bound is the thing
#: to avoid: at 80 a run stops at $18,000 and the largest possible last tick
#: leaves it at $19,440, so the clamp is unreachable and the ceiling goes back
#: to being a backstop that never fires. Raising this without checking that
#: arithmetic against :data:`FLX_RUN_VOLATILITY_PERCENT` puts runs back on the
#: ceiling.
FLX_RUN_TARGET_PERCENT: Final = 80

#: Share of a run's ticks whose shock goes *with* the run rather than against
#: it, as a percent. This is the whole trend engine: a run has no separate
#: drift term, because a steady drift plus a symmetric shock produces a run
#: that still falls a third of the time, which does not read as a run to
#: anyone watching it. Biasing which way the shock points is what makes a bull
#: run mostly go up.
#:
#: It cannot be 100. A run that never once ticks down is a straight line, which
#: is both dull to watch and perfectly safe to trade -- the counter-moves are
#: what make timing an exit a real decision rather than a formality.
FLX_RUN_WITH_TREND_PERCENT: Final = 85

#: Mean reversion is suppressed but not switched off during a run, so a run
#: still feels a pull home and a stalled one drifts back rather than hanging.
#: It is deliberately weak: stopping a run is :data:`FLX_RUN_TARGET_PERCENT`'s
#: job now, and a brake strong enough to stop one on its own would have to be
#: stronger than the calm pull, which is incoherent -- a run would revert
#: harder than a quiet market. Keep it below
#: :data:`FLX_MEAN_REVERSION_PERCENT`.
FLX_RUN_REVERSION_PERCENT: Final = 1

#: Largest shock during a run, as a percent. Drawn with its mode at this
#: maximum rather than uniformly, so large moves are the common case and a run
#: reads as a series of lurches instead of a smooth ramp. Over half a run's
#: ticks clear 4%, against under a quarter before.
FLX_RUN_VOLATILITY_PERCENT: Final = 8

#: The most Flyxcoin one member may buy in a day.
#:
#: The market is the only place in the game where money multiplies. The walk
#: mean-reverts and :func:`flx_cost` quotes one price to buyer and seller alike,
#: so buying below the anchor and selling above it is a round trip that is
#: profitable every time, and its profit is a percentage of whatever bank the
#: member brought -- the exact shape :data:`DAILY_PAYOUT_CAP` exists to stop.
#: Capping the coins bought per day bounds one day's gain in absolute dollars,
#: which turns a season of trading from exponential into linear.
#:
#: Denominated in coins rather than dollars on purpose: the cap then tightens on
#: its own as the price rises, and it cannot be dodged by waiting for a dip.
#: Buying is capped and selling is not, because a member can only sell what they
#: already bought or mined, and mining is bounded by its own cooldown.
FLX_DAILY_BUY_CAP: Final = 100

#: Minutes between price ticks, driven by the background task in
#: ``cogs/market.py``.
FLX_TICK_MINUTES: Final = 5

#: What the market is currently doing. ``calm`` is the resting state; the other
#: two are runs, and differ only in the sign of the drift.
MarketRegime = Literal["calm", "bull", "bear"]


@dataclass(frozen=True, slots=True)
class MarketState:
    """The whole market, as one tick leaves it.

    A run has to outlive the tick that starts it, which a price alone cannot
    express -- so the regime and its remaining length travel with the price and
    are persisted beside it.

    Attributes:
        price: The live Flyxcoin price, in dollars.
        regime: What the market is doing.
        ticks_left: Ticks remaining in the current run, zero while calm.
    """

    price: int
    regime: MarketRegime = "calm"
    ticks_left: int = 0


#: Wallet balance granted to a brand new account.
STARTING_WALLET: Final = 0

#: Bank balance granted to a brand new account.
STARTING_BANK: Final = 1_000

# ----------------------------------------------------------------- mining ---

#: Miner level granted by the owner-only ``adminme`` command.
ADMIN_MINER_LEVEL: Final = 999

#: Flyxcoin mined per successful ``mine`` at :data:`ADMIN_MINER_LEVEL`.
ADMIN_MINE_YIELD: Final = 10

#: Highest level reachable through the ``upgrade`` command.
MAX_MINER_LEVEL: Final = 5

#: Percent chance that ``mine`` yields one Flyxcoin, keyed by miner level.
MINE_CHANCE_PERCENT: Final[dict[int, int]] = {1: 1, 2: 5, 3: 10, 4: 15, 5: 20}

#: Bank cost to advance from the keyed level to the next one.
UPGRADE_COST: Final[dict[int, int]] = {0: 100, 1: 5_000, 2: 20_000, 3: 100_000, 4: 500_000}

# --------------------------------------------------------------- payouts ----

#: Amount credited on a win, as a multiple of the stake. The stake is debited
#: when the bet is placed, so a multiplier of ``2`` returns the stake plus an
#: equal profit. Net profit is therefore ``multiplier - 1`` times the stake.
COINFLIP_RETURN: Final = 2
RPS_RETURN: Final = 3
DICE_RETURN: Final = 6

#: Rock paper scissors returns nothing on a tie. Refunding the tie is what made
#: the game pay +33% and turned it into a money printer that no rate limit could
#: close, because the profit was per play rather than per second. Losing the tie
#: leaves the game at exactly 0%, in line with coinflip, dice, and war.
RPS_TIE_RETURN: Final = 0
ROULETTE_STRAIGHT_RETURN: Final = 35
ROULETTE_COLOR_RETURN: Final = 2

#: Fraction of the bank balance paid out as daily interest.
DAILY_PAYOUT_RATE: Final = 0.10

#: Ceiling on one account's daily interest, in dollars.
#:
#: This is what keeps a season from hyperinflating. A percentage of the bank
#: compounds, and 10% a day is a factor of 1.28e15 over a year, which is more
#: money than the rest of the economy can produce by fifteen orders of
#: magnitude. Capping the payout leaves the rate intact while the bank is small,
#: so early play feels the same, then flattens growth to a straight line. Every
#: other source is already linear, and linear cannot run away inside a season.
#:
#: The cap is per account per day, and it stayed exactly that when the payout
#: became automatic. What the schedule changed is who collects and how often at
#: most: a claim gated by an in-memory cooldown was reset by every restart,
#: while a once-a-day tick cannot pay twice. The bound is therefore tighter
#: than it was, not looser -- but it now applies to every account rather than
#: only the ones that showed up, so total issuance scales with the number of
#: accounts. That is linear in accounts and capped per account, so it stays
#: inside a season; it is the reason a seeded second account is a straight
#: multiplier on the only faucet that compounds.
DAILY_PAYOUT_CAP: Final = 10_000

#: Inclusive bounds on a successful ``beg``.
BEG_MIN: Final = 1
BEG_MAX: Final = 100

#: One-in-N odds of a ``beg`` succeeding.
BEG_SUCCESS_ODDS: Final = 2

# -------------------------------------------------------------- security ----

#: Highest wallet security level reachable through the ``secure`` command.
MAX_SECURITY_LEVEL: Final = 5

#: Percent chance that a robbery succeeds against the keyed security level.
#:
#: Level 0 is 50%, which is exactly what ``rob`` paid before security existed,
#: so an unprotected wallet is no safer than it ever was. The top level is
#: deliberately not zero: a wallet nobody can ever rob removes the reason to
#: bank money at all, and turns a defensive purchase into a permanent immunity
#: that ends the interaction rather than pricing it.
ROB_SUCCESS_PERCENT: Final[dict[int, int]] = {0: 50, 1: 40, 2: 30, 3: 22, 4: 15, 5: 10}

#: Bank cost to advance wallet security from the keyed level to the next.
#:
#: Security only ever destroys money -- it is bought from the bank and pays
#: nothing back -- so it is a sink, and the prices climb steeply enough that
#: maxing it out is a season-long goal rather than an early purchase.
SECURITY_COST: Final[dict[int, int]] = {
    0: 2_500,
    1: 15_000,
    2: 60_000,
    3: 250_000,
    4: 1_000_000,
}

# ----------------------------------------------------------------- reset ----

#: How long a run of self-resets stays "consecutive".
#:
#: Two resets less than this apart are one chain, and each link in it seeds
#: half of the one before. A gap this long breaks the chain, so a member who
#: leaves it alone for a day starts again at the full :data:`STARTING_BANK`.
#: That is what bounds the faucet: a member may reset as often as they like,
#: but every seed after the first is one they made cheaper themselves, and the
#: whole chain totals less than two hours of begging.
RESET_CYCLE_SECONDS: Final = 60 * 60 * 24

#: How many self-resets in one chain are seeded at all. Each one before this
#: halves the previous seed; every one after it hands over an empty account.
RESET_SEED_HALVINGS: Final = 3


def reset_seed(chained_resets: int) -> int:
    """Return the bank balance a self-reset hands the fresh account.

    The first reset of a chain is a genuine restart and seeds
    :data:`STARTING_BANK`; each one after it halves, and past
    :data:`RESET_SEED_HALVINGS` a reset seeds nothing at all.

    That schedule is what makes resetting a last resort rather than a strategy.
    Nothing stops a member from resetting again immediately -- losing
    everything and starting over is allowed to be a bad day, not an error
    message -- but doing it repeatedly pays less each time, so gambling the
    seed away and going again is a losing move rather than a free one.

    Args:
        chained_resets: How many resets the member has already taken in the
            current chain, which is zero once the chain has expired.

    Returns:
        Dollars to seed the new account's bank with, which may be zero.
    """
    if chained_resets >= RESET_SEED_HALVINGS:
        return 0
    return STARTING_BANK >> chained_resets


def chained_resets(recorded: int, last_reset: float | None, now: float) -> int:
    """Return how many resets count as consecutive with one taken now.

    The stored count is only meaningful while the chain is alive: a member
    whose last reset was over :data:`RESET_CYCLE_SECONDS` ago is starting a
    new one, and reads as zero however many they took before.

    Args:
        recorded: The count stored against the member.
        last_reset: Unix timestamp of their last self-reset, or ``None`` if
            they have never reset.
        now: The current unix timestamp.

    Returns:
        The live chain length, which the seed schedule is keyed by.
    """
    if last_reset is None or now - last_reset >= RESET_CYCLE_SECONDS:
        return 0
    return recorded


# -------------------------------------------------------------- transfers ---

#: Share of a member-to-member cash transfer withheld as tax.
#:
#: Any rate above zero is enough to send large transfers down the Flyxcoin rail
#: instead, because :func:`flx_cost` quotes one price to a buyer and a seller
#: alike, so a round trip through coins costs nothing but the drift between the
#: buy and the sell. What actually splits the two rails is granularity: coins
#: move in whole units, so Flyxcoin cannot carry anything smaller than one
#: coin's price. This rate therefore prices the convenience of the small rail
#: rather than steering the large one, and raising it steers nothing.
TRANSFER_TAX_RATE: Final = 0.05

#: Share of the tax that feeds the lottery pot, with the remainder going to the
#: creator's bank. The two halves are the whole tax, so a transfer is a pure
#: redistribution rather than a sink -- unlike ``secure``, it destroys nothing.
#: That is safe only because a transfer creates nothing either: the pair always
#: ends poorer by the half they cannot recover, which is what
#: ``tests/test_antiabuse.py`` pins down.
TRANSFER_POT_SHARE: Final = 0.5

#: Smallest transfer ``pay`` accepts.
#:
#: The tax rounds up, so a one dollar transfer would be taxed a dollar and
#: deliver nothing. A floor keeps every transfer worth more to the recipient
#: than the tax takes, at any rate the settings allow.
MIN_TRANSFER: Final = 100

#: Share of a bounty destroyed when it is posted.
#:
#: A bounty is money handed to whoever next robs the target, which makes it a
#: transfer with a robbery in the middle. It must therefore never be cheaper
#: than ``pay``, or a colluding pair would post bounties on each other instead
#: of paying; ``tests/test_antiabuse.py`` pins it at or above the transfer tax.
#: Unlike that tax the fee is destroyed outright, so posting a bounty is a sink.
BOUNTY_FEE_RATE: Final = 0.10

#: Smallest bounty ``bounty`` accepts, so the fee is never rounded to nothing.
MIN_BOUNTY: Final = 100


def bounty_fee(amount: int) -> int:
    """Return the dollars destroyed when a bounty of ``amount`` is posted.

    Rounded up, so the fee never falls below its rate.
    """
    return math.ceil(amount * BOUNTY_FEE_RATE)


@dataclass(frozen=True, slots=True)
class TransferSplit:
    """How one taxed transfer divides up.

    Attributes:
        amount: Debited from the sender.
        tax: Withheld from ``amount``.
        net: Credited to the recipient.
        pot_share: Added to the lottery pot.
        creator_share: Credited to the creator's bank, or destroyed when no
            creator is configured.
    """

    amount: int
    tax: int
    net: int
    pot_share: int
    creator_share: int


# ------------------------------------------------------------- cooldowns ----

#: Begging creates money from nothing, so its cooldown is what bounds the
#: faucet: at 3 seconds it produced about $30,000 an hour, more than a maximum
#: level miner. At 60 it produces about $1,500.
BEG_COOLDOWN_SECONDS: Final = 60
MINE_COOLDOWN_SECONDS: Final = 60 * 60
ROB_COOLDOWN_SECONDS: Final = 60 * 60

#: Slots is the one game with a timer of its own. Its edge is negative like
#: every other game's, so this is not what keeps it from printing money; it is
#: there because members were spamming it, and a spin every five minutes turns
#: it from a grind back into a game.
SLOTS_COOLDOWN_SECONDS: Final = 5 * 60

#: The daily payout has no cooldown because it is no longer claimed. It is paid
#: to every account on a schedule, and bounded by :data:`DAILY_PAYOUT_CAP` once
#: per calendar day -- see :data:`DAILY_PAYOUT_PERIOD_SECONDS`.
DAILY_PAYOUT_PERIOD_SECONDS: Final = 60 * 60 * 24

# ---------------------------------------------------------------- games -----

#: How many entries the leaderboard commands return.
LEADERBOARD_SIZE: Final = 10

#: How many holders the ``flx`` info embed names. Shorter than the leaderboard
#: on purpose: the embed's job is the market, and the holdings are context
#: beside it rather than a board of their own.
FLX_HOLDERS_SHOWN: Final = 3

RockPaperScissors = Literal["rock", "paper", "scissors"]
RPS_MOVES: Final[tuple[RockPaperScissors, ...]] = ("rock", "paper", "scissors")

#: Which move each move defeats.
_RPS_BEATS: Final[dict[str, str]] = {"rock": "scissors", "paper": "rock", "scissors": "paper"}

CoinSide = Literal["heads", "tails"]
COIN_SIDES: Final[tuple[CoinSide, ...]] = ("heads", "tails")

DICE_SIDES: Final = 6

#: An American roulette wheel: 0, 00, and 1-36. ``"00"`` is kept as a string
#: because Python parses the literal ``00`` as the integer ``0``, which would
#: silently collapse the two green pockets into one.
ROULETTE_WHEEL: Final[tuple[int | str, ...]] = (0, "00", *range(1, 37))

ROULETTE_RED: Final[frozenset[int]] = frozenset(
    {1, 3, 5, 7, 9, 12, 14, 16, 18, 19, 21, 23, 25, 27, 30, 32, 34, 36}
)
ROULETTE_BLACK: Final[frozenset[int]] = frozenset(
    {2, 4, 6, 8, 10, 11, 13, 15, 17, 20, 22, 24, 26, 28, 29, 31, 33, 35}
)


# ----------------------------------------------------------------- slots ----


@dataclass(frozen=True, slots=True)
class SlotSymbol:
    """One symbol on a slot reel.

    Attributes:
        emoji: How the symbol is drawn in Discord.
        name: Plural plain-text name, so a win reads as "Three cherries!".
        triple_return: Stake multiplier returned for three of this symbol.
        pays_on_pair: Whether exactly two of this symbol pays
            :data:`SLOT_PAIR_RETURN`.
    """

    emoji: str
    name: str
    triple_return: int
    pays_on_pair: bool = False


#: The reel. Every symbol is equally likely, and all three reels are identical,
#: so the 216 possible spins are uniform and the return is exactly computable.
#: `tests/test_economy.py` enumerates every one of them and asserts the house
#: edge, so changing a payout here fails the test until the table is retuned.
SLOT_REEL: Final[tuple[SlotSymbol, ...]] = (
    SlotSymbol("\N{CHERRIES}", "cherries", triple_return=9),
    SlotSymbol("\N{LEMON}", "lemons", triple_return=11),
    SlotSymbol("\N{GRAPES}", "grapes", triple_return=15),
    SlotSymbol("\N{BELL}", "bells", triple_return=22),
    SlotSymbol("\N{WHITE MEDIUM STAR}", "stars", triple_return=35, pays_on_pair=True),
    SlotSymbol("\N{GEM STONE}", "gems", triple_return=55, pays_on_pair=True),
)

#: Reels in one spin.
SLOT_REEL_COUNT: Final = 3

#: Stake multiplier returned for exactly two of a symbol whose
#: :attr:`SlotSymbol.pays_on_pair` is set. Two of anything else pays nothing.
SLOT_PAIR_RETURN: Final = 2

# ------------------------------------------------------------------ cards ---

#: Rank values, where 11 through 14 are jack, queen, king, and ace.
CARD_RANKS: Final[tuple[int, ...]] = tuple(range(2, 15))

CARD_SUITS: Final[tuple[str, ...]] = ("♠", "♥", "♦", "♣")

#: Display names for the ranks that are not written as a number.
_RANK_NAMES: Final[dict[int, str]] = {11: "J", 12: "Q", 13: "K", 14: "A"}


@dataclass(frozen=True, slots=True)
class Card:
    """A playing card.

    Attributes:
        rank: 2 through 14, where 14 is an ace.
        suit: One of :data:`CARD_SUITS`.
    """

    rank: int
    suit: str

    def __str__(self) -> str:
        """Render the card the way it is shown in Discord, such as ``A♠``."""
        return f"{_RANK_NAMES.get(self.rank, str(self.rank))}{self.suit}"


#: A standard 52-card deck.
DECK: Final[tuple[Card, ...]] = tuple(
    Card(rank, suit) for rank in CARD_RANKS for suit in CARD_SUITS
)

#: Stake multiplier returned when the player's card beats the dealer's. A tie
#: returns the stake, so war is an exactly fair game like coinflip and dice.
WAR_WIN_RETURN: Final = 2
WAR_TIE_RETURN: Final = 1


def net_worth(wallet: int, bank: int, crypto: int, price: int = FLX_PRICE) -> int:
    """Return a member's total net worth in dollars.

    Args:
        wallet: Undeposited cash.
        bank: Deposited cash.
        crypto: Flyxcoin held.
        price: Dollar value of one Flyxcoin. Defaults to the base
            :data:`FLX_PRICE`; a caller holding a live quote should pass it.

    Returns:
        Wallet plus bank plus the dollar value of the Flyxcoin.
    """
    return wallet + bank + (crypto * price)


def flx_cost(amount: int, price: int = FLX_PRICE) -> int:
    """Return the dollar cost of ``amount`` Flyxcoin at ``price``."""
    return amount * price


def flx_cost_share(cost: int, held: int, amount: int) -> int:
    """Return how much of what ``held`` coins cost goes with ``amount`` of them.

    Average cost: every coin in a holding cost the same, whenever it was
    bought. The last coins out take whatever rounding left behind, so an empty
    holding always cost nothing.
    """
    return cost * amount // held


def affordable_flx(bank: int, price: int = FLX_PRICE) -> int:
    """Return the most Flyxcoin that ``bank`` dollars can buy at ``price``."""
    return bank // price


def daily_payout(bank: int, cap: int | None = None) -> int:
    """Return one day's interest for a given bank balance.

    This is the whole rule. The scheduled job in ``cogs/economy.py`` decides
    *when* every account is paid and ``Database.pay_daily_interest`` decides
    that it happens once, but neither one recomputes the amount: a bulk
    ``UPDATE ... SET bank = bank + MIN(bank / 10, cap)`` would fork the
    rounding into SQL, where no unit test can reach it.

    Args:
        bank: The member's current bank balance.
        cap: Ceiling on the payout. Defaults to :data:`DAILY_PAYOUT_CAP`.

    Returns:
        A tenth of the bank, never more than the cap.
    """
    ceiling = DAILY_PAYOUT_CAP if cap is None else cap
    return min(int(bank * DAILY_PAYOUT_RATE), ceiling)


def split_transfer(amount: int, rate: float = TRANSFER_TAX_RATE) -> TransferSplit:
    """Divide a transfer into the recipient's share and the tax's two halves.

    The tax rounds up, so no transfer is ever free. The halves round in the
    creator's favour, which means the odd dollar is destroyed rather than
    recycled whenever no creator is configured -- the safe direction for a
    rounding rule to lean.

    Args:
        amount: Dollars the sender is debited. Must be at least
            :data:`MIN_TRANSFER`.
        rate: Share withheld as tax. Must leave the recipient something, which
            the settings enforce by bounding it well below 1.

    Returns:
        The split, whose ``net`` and ``tax`` always add back up to ``amount``.

    Raises:
        ValueError: If ``amount`` is below :data:`MIN_TRANSFER`.
    """
    if amount < MIN_TRANSFER:
        msg = f"transfer must be at least {MIN_TRANSFER}, got {amount}"
        raise ValueError(msg)

    tax = math.ceil(amount * rate)
    pot_share = int(tax * TRANSFER_POT_SHARE)
    return TransferSplit(
        amount=amount,
        tax=tax,
        net=amount - tax,
        pot_share=pot_share,
        creator_share=tax - pot_share,
    )


def upgrade_cost(miner_level: int) -> int | None:
    """Return the bank cost to upgrade from ``miner_level``.

    Args:
        miner_level: The member's current miner level.

    Returns:
        The cost in dollars, or ``None`` when the miner is already at
        :data:`MAX_MINER_LEVEL` or above.
    """
    return UPGRADE_COST.get(miner_level)


def mine_chance_percent(miner_level: int) -> int:
    """Return the percent chance that a miner at ``miner_level`` yields a coin."""
    return MINE_CHANCE_PERCENT.get(miner_level, 0)


#: Fallback random source. Game outcomes, so a seedable PRNG is correct here.
_DEFAULT_RNG: Final = random.Random()  # noqa: S311


def roll_mine(miner_level: int, rng: random.Random | None = None) -> int:
    """Roll a mining attempt.

    Args:
        miner_level: The member's current miner level.
        rng: Random source, injectable for deterministic tests.

    Returns:
        The number of Flyxcoin mined, which is zero on an unsuccessful roll.
    """
    source = rng if rng is not None else _DEFAULT_RNG
    if miner_level >= ADMIN_MINER_LEVEL:
        return ADMIN_MINE_YIELD
    chance = mine_chance_percent(miner_level)
    return 1 if chance and source.randint(1, 100) <= chance else 0


def security_cost(security_level: int) -> int | None:
    """Return the bank cost to raise wallet security from ``security_level``.

    Args:
        security_level: The member's current security level.

    Returns:
        The cost in dollars, or ``None`` when security is already at
        :data:`MAX_SECURITY_LEVEL` or above.
    """
    return SECURITY_COST.get(security_level)


def rob_success_percent(security_level: int) -> int:
    """Return the percent chance a robbery beats ``security_level``.

    Args:
        security_level: The victim's current security level. A level past the
            top of the table is clamped to it, so a hand-edited row cannot make
            a wallet unrobbable.

    Returns:
        The chance the theft succeeds, which is never zero.
    """
    clamped = min(max(security_level, 0), MAX_SECURITY_LEVEL)
    return ROB_SUCCESS_PERCENT[clamped]


def roll_rob(security_level: int, rng: random.Random | None = None) -> bool:
    """Roll a robbery against a wallet defended at ``security_level``.

    Args:
        security_level: The victim's current security level.
        rng: Random source, injectable for deterministic tests.

    Returns:
        Whether the robbery succeeds.
    """
    source = rng if rng is not None else _DEFAULT_RNG
    return source.randint(1, 100) <= rob_success_percent(security_level)


def parse_market_target(raw: str) -> MarketRegime | None:
    """Parse what the owner is asking the market to do, mirroring :func:`parse_roulette_bet`.

    ``neutral`` is the member-facing word for :data:`MarketRegime` ``calm``:
    the regimes are named for what the price is doing, but the owner asking for
    one is asking for a run to *stop*, and "calm" reads like a description
    rather than an instruction.

    Args:
        raw: User input, such as ``"bull"``, ``"BEAR"``, or ``"neutral"``.

    Returns:
        The regime asked for, or ``None`` if the input is none of them.
    """
    cleaned = raw.strip().lower()
    if cleaned == "bull":
        return "bull"
    if cleaned == "bear":
        return "bear"
    if cleaned == "neutral":
        return "calm"
    return None


def flx_run_goal(direction: Literal["bull", "bear"]) -> int:
    """Return the price a run of ``direction`` travels to before it ends.

    A run ends by arriving here rather than by exhausting its ticks, which is
    what makes one land *near* a bound instead of either stopping wherever its
    length happened to run out or pinning against the bound itself.

    Args:
        direction: Which way the run is going.

    Returns:
        The price that ends a run of that direction.
    """
    bound = FLX_PRICE_CEILING if direction == "bull" else FLX_PRICE_FLOOR
    return round(FLX_PRICE + (bound - FLX_PRICE) * FLX_RUN_TARGET_PERCENT / 100)


def start_run(
    state: MarketState,
    direction: Literal["bull", "bear"],
    rng: random.Random | None = None,
) -> MarketState:
    """Return ``state`` with a run of ``direction`` just begun.

    The single place a run's length is drawn, shared by the random start inside
    :func:`next_flx_market` and by the owner-only trigger in ``cogs/admin.py``.
    A triggered run is therefore the same object as a spontaneous one, drawn
    from the same distribution -- there is nothing in a run's shape, length, or
    price path that could tell a member which kind they are watching.

    The price is not moved here. The run begins on the next scheduled tick, so
    starting one takes the same path through :func:`next_flx_market` either way
    rather than a second, subtly different one.

    Args:
        state: The market before the run.
        direction: Which way the run should go.
        rng: Random source, injectable for deterministic tests.

    Returns:
        The market with the run armed, at the same price.
    """
    source = rng if rng is not None else _DEFAULT_RNG
    return MarketState(
        price=state.price,
        regime=direction,
        ticks_left=source.randint(FLX_RUN_MIN_TICKS, FLX_RUN_MAX_TICKS),
    )


def end_run(state: MarketState) -> MarketState:
    """Return ``state`` with any run over, at the same price.

    The counterpart to :func:`start_run`, and deliberately as small: it ends
    the *regime*, and moves no price. What brings the price home is the calm
    tick's snapback -- :data:`FLX_SNAPBACK_REVERSION_PERCENT` of the gap while
    the price is outside :data:`FLX_CALM_BAND_PERCENT` -- which is the same
    path a run that ended on its own takes, and takes
    :func:`flx_snapback_ticks` to finish.

    Setting the price back to :data:`FLX_PRICE` here would be quicker and
    wrong: no tick can move the price that far at once, so a member watching
    would see a jump the market cannot otherwise produce, which is exactly the
    kind of tell a cancelled run should not leave behind.

    Args:
        state: The market to calm. Already calm is fine, and is a no-op.

    Returns:
        The market with no run in flight, at the same price.
    """
    return MarketState(price=state.price, regime="calm", ticks_left=0)


def flx_snapback_ticks(price: int) -> int:
    """Return how many calm ticks it takes ``price`` to reach the calm band.

    Ignores the shock, which is small next to the snapback and points either
    way, so this is the shape of the return home rather than a promise about
    one. Used to tell the owner how long a cancelled run takes to unwind.

    Args:
        price: The price the run left behind.

    Returns:
        Ticks until the price is back inside :data:`FLX_CALM_BAND_PERCENT` of
        the anchor. Zero if it is already there.
    """
    band = FLX_PRICE * FLX_CALM_BAND_PERCENT / 100
    gap = float(abs(FLX_PRICE - price))
    ticks = 0
    while gap > band:
        gap *= 1 - FLX_SNAPBACK_REVERSION_PERCENT / 100
        ticks += 1
    return ticks


def next_flx_market(state: MarketState, rng: random.Random | None = None) -> MarketState:
    """Advance the market by one tick.

    A calm tick pulls the gap back toward :data:`FLX_PRICE`, applies a shock of
    up to :data:`FLX_VOLATILITY_PERCENT`, and clamps to
    ``[FLX_PRICE_FLOOR, FLX_PRICE_CEILING]``. The pull is
    :data:`FLX_MEAN_REVERSION_PERCENT` inside :data:`FLX_CALM_BAND_PERCENT` of
    the anchor and :data:`FLX_SNAPBACK_REVERSION_PERCENT` outside it, which is
    the difference between hovering and being hauled home: a quiet market only
    ever feels the gentle one, and a run's aftermath only ever feels the other.

    One calm tick in :data:`FLX_RUN_ODDS` instead starts a run, which lasts
    between :data:`FLX_RUN_MIN_TICKS` and :data:`FLX_RUN_MAX_TICKS`. Raising
    :data:`FLX_VOLATILITY_PERCENT` alone could never produce this: mean
    reversion erases a one-tick spike within the hour, so a *run* needs state
    that survives the tick, which is why this takes and returns a whole
    :class:`MarketState` rather than a price.

    A run's trend is a bias on which way its shock points --
    :data:`FLX_RUN_WITH_TREND_PERCENT` of its ticks go with it -- and not a
    drift added underneath a symmetric shock. That distinction is the whole
    character of a run: a drift big enough to be felt still leaves a third of
    its ticks red, so it reads as a choppy market that happens to end higher,
    while biasing the sign reads as a run. The magnitude is drawn with its mode
    at :data:`FLX_RUN_VOLATILITY_PERCENT` rather than uniformly, so the moves
    that do land are mostly large ones.

    A run ends by *arriving* at :func:`flx_run_goal` -- $18,000 for a bull,
    $6,000 for a bear -- and only falls back on its tick deadline when it has
    not got there in time, which about one run in six does not. Ending on
    arrival is what makes a run land near a bound without ever reaching one:
    the shock bias points the price at an equilibrium near $100,000, so at
    $18,000 a bull tick is still worth about +3% and neither the reversion nor
    the band is doing anything to stop it. Run on ticks alone, a run instead
    stopped wherever its length ran out or sat clamped against $20,000.

    The bounds are therefore a backstop that never fires rather than the
    mechanism: the largest tick that can follow a price just under the goal
    still lands short of the clamp. When the run ends the calm reversion drags
    the price home over the next hour or two, which is what makes the move read
    as a run and a recovery instead of a permanent step -- a run takes nothing
    with it, and a member who does not sell before it ends keeps nothing.

    Args:
        state: The market before this tick.
        rng: Random source, injectable for deterministic tests.

    Returns:
        The market after this tick. The price is always at least $1.
    """
    source = rng if rng is not None else _DEFAULT_RNG

    regime: MarketRegime = state.regime
    ticks_left = state.ticks_left
    if regime == "calm" and source.randint(1, FLX_RUN_ODDS) == 1:
        started = start_run(state, "bull" if source.random() < 0.5 else "bear", source)
        regime, ticks_left = started.regime, started.ticks_left

    if regime == "calm":
        # Gentle inside the band, hard outside it -- so an ordinary quiet tick
        # is unchanged and only a run's aftermath is hauled back.
        adrift = abs(FLX_PRICE - state.price) > FLX_PRICE * FLX_CALM_BAND_PERCENT / 100
        reversion = FLX_SNAPBACK_REVERSION_PERCENT if adrift else FLX_MEAN_REVERSION_PERCENT
        shock = source.uniform(-FLX_VOLATILITY_PERCENT, FLX_VOLATILITY_PERCENT) / 100
    else:
        reversion = FLX_RUN_REVERSION_PERCENT
        # Mode at the maximum, so a run's ticks cluster near the top of its
        # range: big jumps are the common case rather than the tail.
        magnitude = source.triangular(0, FLX_RUN_VOLATILITY_PERCENT, FLX_RUN_VOLATILITY_PERCENT)
        # The trend is the *sign* bias, not a drift term added underneath it.
        towards = 1 if regime == "bull" else -1
        with_trend = source.randint(1, 100) <= FLX_RUN_WITH_TREND_PERCENT
        shock = magnitude / 100 * (towards if with_trend else -towards)

    reverted = state.price + (FLX_PRICE - state.price) * reversion / 100
    moved = reverted * (1 + shock)
    clamped = min(FLX_PRICE_CEILING, max(FLX_PRICE_FLOOR, moved))

    price = max(1, round(clamped))

    if regime != "calm":
        ticks_left -= 1
        goal = flx_run_goal(regime)
        arrived = price >= goal if regime == "bull" else price <= goal
        if arrived or ticks_left <= 0:
            regime, ticks_left = "calm", 0

    return MarketState(price=price, regime=regime, ticks_left=ticks_left)


def flx_buy_allowance(bought_today: int, cap: int = FLX_DAILY_BUY_CAP) -> int:
    """Return how much more Flyxcoin a member may buy today.

    Args:
        bought_today: Coins the member has already bought today.
        cap: The daily ceiling. Defaults to :data:`FLX_DAILY_BUY_CAP`.

    Returns:
        Coins still available to buy, never negative.
    """
    return max(0, cap - bought_today)


def rps_outcome(player: str, bot_move: str) -> Literal["win", "lose", "tie"]:
    """Return the result of a rock-paper-scissors round from the player's view."""
    if player == bot_move:
        return "tie"
    return "win" if _RPS_BEATS[player] == bot_move else "lose"


def roulette_color(pocket: int | str) -> Literal["red", "black", "green"]:
    """Return the color of a roulette pocket."""
    if pocket in ROULETTE_RED:
        return "red"
    if pocket in ROULETTE_BLACK:
        return "black"
    return "green"


def parse_roulette_bet(raw: str) -> int | str | None:
    """Parse a raw roulette bet into a wheel pocket or a color.

    Args:
        raw: User input, such as ``"red"``, ``"00"``, or ``"17"``.

    Returns:
        ``"red"``/``"black"`` for a color bet, a pocket from
        :data:`ROULETTE_WHEEL` for a straight bet, or ``None`` when the input is
        not a valid bet.
    """
    bet = raw.strip().lower()
    if bet in {"red", "black"}:
        return bet
    if bet == "00":
        return "00"
    try:
        pocket = int(bet)
    except ValueError:
        return None
    return pocket if pocket in ROULETTE_WHEEL else None


def spin_slots(rng: random.Random | None = None) -> tuple[SlotSymbol, ...]:
    """Spin the reels.

    Args:
        rng: Random source, injectable for deterministic tests.

    Returns:
        One symbol per reel, in display order.
    """
    source = rng if rng is not None else _DEFAULT_RNG
    return tuple(source.choice(SLOT_REEL) for _ in range(SLOT_REEL_COUNT))


def slots_payout_multiplier(reels: Sequence[SlotSymbol]) -> int:
    """Return the stake multiplier won by a spin.

    Three of a kind pays that symbol's :attr:`SlotSymbol.triple_return`.
    Otherwise, exactly two of a symbol that pays on pairs returns
    :data:`SLOT_PAIR_RETURN`. Anything else loses.

    Args:
        reels: The spun symbols.

    Returns:
        The multiplier to credit, or ``0`` for a losing spin.
    """
    first = reels[0]
    if all(symbol == first for symbol in reels):
        return first.triple_return

    for symbol in reels:
        # Three reels cannot hold two pairs, so the first match is the only one.
        if symbol.pays_on_pair and reels.count(symbol) == 2:
            return SLOT_PAIR_RETURN
    return 0


def draw_cards(count: int, rng: random.Random | None = None) -> list[Card]:
    """Deal cards off the top of a freshly shuffled deck.

    Cards are dealt without replacement, so two cards can never be identical.

    Args:
        count: How many cards to deal.
        rng: Random source, injectable for deterministic tests.

    Returns:
        The dealt cards.

    Raises:
        ValueError: If more cards are requested than a deck holds.
    """
    if not 0 <= count <= len(DECK):
        msg = f"cannot deal {count} cards from a {len(DECK)}-card deck"
        raise ValueError(msg)
    source = rng if rng is not None else _DEFAULT_RNG
    return source.sample(list(DECK), count)


def war_payout_multiplier(player: Card, dealer: Card) -> int:
    """Return the stake multiplier won by a hand of war.

    Args:
        player: The player's card.
        dealer: The dealer's card.

    Returns:
        :data:`WAR_WIN_RETURN` for a higher card, :data:`WAR_TIE_RETURN` to push
        an equal rank, or ``0`` for a lower card. Suits never break a tie.
    """
    if player.rank > dealer.rank:
        return WAR_WIN_RETURN
    if player.rank == dealer.rank:
        return WAR_TIE_RETURN
    return 0


def roulette_payout_multiplier(bet: int | str, pocket: int | str) -> int:
    """Return the stake multiplier won by ``bet`` against a spun ``pocket``.

    Args:
        bet: A parsed bet from :func:`parse_roulette_bet`.
        pocket: The pocket the ball landed in.

    Returns:
        The multiplier to credit, or ``0`` for a losing bet.
    """
    if bet in {"red", "black"}:
        return ROULETTE_COLOR_RETURN if roulette_color(pocket) == bet else 0
    return ROULETTE_STRAIGHT_RETURN if bet == pocket else 0


#: The table limit on the season's last day, when there is little left to save
#: money for. Every game still pays back at most what it takes in on average, so
#: this widens the swings and creates nothing.
LAST_DAY_MAX_BET: Final = 1_000_000


def table_limit(max_bet: int, today: datetime.date) -> int:
    """Return the most one wager may stake today: ``max_bet``, or more on December 31.

    Never less than ``max_bet``, so a server that plays higher keeps its limit.
    """
    last_day = (today.month, today.day) == (12, 31)
    return max(max_bet, LAST_DAY_MAX_BET) if last_day else max_bet


def closing_season(today: datetime.date) -> int:
    """Return the year of the season an owner closing one today must mean.

    A season is named for its calendar year, but the close is run by hand on
    either side of midnight on January 1. Looking a month back makes both the
    same season, and means a second close in January is refused as a repeat
    rather than ending the season that has just begun.
    """
    return (today - datetime.timedelta(days=31)).year
