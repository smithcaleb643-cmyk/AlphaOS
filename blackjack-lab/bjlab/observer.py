"""What an observer is allowed to know, kept apart from the true shoe.

The simulator and the replay engine both feed this class, and it is the only
place a selection decision is made.  It has no access to the shoe: it sees a
rank only when `see()` is called, so a hidden rank cannot enter the count.

Estimating the cards that remain
--------------------------------
The brief's test is `52 * running_count >= 2 * (312 - cards_used)`.  When every
card is seen, `cards_used` is unambiguous.  When some are hidden there are two
defensible readings, and both are implemented:

``pool`` (default)
    remaining = 312 - cards whose rank was seen.
    Cards that left the shoe unseen (burn card, unturned down card, a card the
    observer failed to read) are statistically indistinguishable from cards
    still in the shoe, so they stay in the unseen pool.  The running count
    divided by this pool is an unbiased estimate of the count density of the
    undealt cards.  This is the conservative choice: hidden cards can only
    make the estimated true count smaller in magnitude.

``naive``
    remaining = 312 - every card the observer knows has left the shoe, seen
    or not.  This divides by the cards physically left, which overstates the
    true count whenever cards were hidden.

In the reference model every card is seen, and the two are identical.
"""
from __future__ import annotations

from .rules import HIGH_CARDS_PER_SHOE, SHOE_SIZE, hilo, selection_test

CARDS_PER_RANK = SHOE_SIZE // 13  # 24 of each rank from ace to nine
TEN_VALUE_PER_SHOE = 4 * CARDS_PER_RANK  # 96 tens, jacks, queens and kings


class Observer:
    __slots__ = (
        "estimator",
        "tc_threshold",
        "confirmed",
        "running",
        "seen",
        "unseen_known",
        "high_seen",
        "rank_seen",
    )

    def __init__(self, estimator: str = "pool", tc_threshold: int = 2):
        if estimator not in ("pool", "naive"):
            raise ValueError("estimator must be 'pool' or 'naive'")
        self.estimator = estimator
        self.tc_threshold = tc_threshold
        self.confirmed = False  # no shuffle has been witnessed yet
        self.running = 0
        self.seen = 0
        self.unseen_known = 0
        self.high_seen = 0
        self.rank_seen = [0] * 11

    # -- events -----------------------------------------------------------
    def on_shuffle(self, known_burn: int = 0) -> None:
        """A shuffle was witnessed: the shoe boundary is confirmed and the count restarts."""
        self.confirmed = True
        self.running = 0
        self.seen = 0
        self.unseen_known = known_burn
        self.high_seen = 0
        self.rank_seen = [0] * 11

    def mark_unknown(self) -> None:
        """The history of the current shoe is not trustworthy; wait for the next shuffle."""
        self.confirmed = False
        self.running = 0
        self.seen = 0
        self.unseen_known = 0
        self.high_seen = 0
        self.rank_seen = [0] * 11

    def see(self, rank: int) -> None:
        self.running += hilo(rank)
        self.seen += 1
        self.rank_seen[rank] += 1
        if rank == 1 or rank == 10:
            self.high_seen += 1

    def unseen(self, n: int = 1) -> None:
        """A card left the shoe and the observer knows it, but not its rank."""
        self.unseen_known += n

    def reveal(self, rank: int) -> None:
        """A card previously registered with `unseen()` is turned face up."""
        if self.unseen_known > 0:
            self.unseen_known -= 1
        self.see(rank)

    # -- knowledge --------------------------------------------------------
    def remaining_estimate(self) -> int:
        if self.estimator == "naive":
            return SHOE_SIZE - self.seen - self.unseen_known
        return SHOE_SIZE - self.seen

    def impossible(self) -> str | None:
        """Say why the cards seen since the last shuffle cannot all come from one six-deck shoe, or None.

        Uses only cards already seen.  A real shoe can never trip this, so it
        marks a faulty record: most likely a shuffle that was not recorded.
        """
        if self.seen + self.unseen_known > SHOE_SIZE:
            return f"{self.seen + self.unseen_known} cards have left a shoe of {SHOE_SIZE}"
        for rank in range(1, 11):
            limit = TEN_VALUE_PER_SHOE if rank == 10 else CARDS_PER_RANK
            if self.rank_seen[rank] > limit:
                name = "ten-value cards" if rank == 10 else ("aces" if rank == 1 else f"{rank}s")
                return f"{self.rank_seen[rank]} {name} seen where a shoe holds {limit}"
        return None

    def selects(self) -> bool:
        """The frozen selection test, using only what has been observed so far."""
        if not self.confirmed:
            return False
        remaining = self.remaining_estimate()
        if remaining <= 0:
            return False  # nothing is left to bet on; never reached while a real shoe is in play
        return selection_test(self.running, remaining, self.tc_threshold)

    def true_count(self) -> float:
        """For display only.  Decisions use the exact integer test in `selects()`."""
        rem = self.remaining_estimate()
        return 52.0 * self.running / rem if rem > 0 else float("nan")

    def p_high_next(self) -> float:
        """Model-based chance that the next unseen card is a ten-value card or an ace.

        Uses the unseen pool, so it is valid with hidden cards.  The fresh-shoe
        value is 120/312 = 5/13.
        """
        pool = SHOE_SIZE - self.seen
        return (HIGH_CARDS_PER_SHOE - self.high_seen) / pool if pool > 0 else float("nan")

    def snapshot(self) -> dict:
        return {
            "confirmed": self.confirmed,
            "running_count": self.running,
            "cards_seen": self.seen,
            "cards_unseen_known": self.unseen_known,
            "remaining_estimate": self.remaining_estimate(),
            "selected": self.selects(),
        }
