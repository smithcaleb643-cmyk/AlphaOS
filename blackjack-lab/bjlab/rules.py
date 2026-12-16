"""Frozen rules, decision tables and simulation configuration.

Everything in this module is transcribed from the experiment brief (sections 1
and 2), not from the C++ source.  The tables are written out cell by cell so a
reader can compare them with the brief line by line; tests/test_tables.py then
checks them against the frozen C++ decision functions by exhaustive
enumeration.

Conventions used throughout the project
---------------------------------------
* A card is an int 1..10.  1 is an ace, 10 is any ten-value card (10, J, Q, K).
* Money is an int number of tenths of a dollar ("tenths").  $1 == 10 tenths.
  Integer money keeps every balance exact, including the 6:5 payout ($1.20).
* A "unit" is one initial stake ($1).
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, fields

DECKS = 6
SHOE_SIZE = 52 * DECKS  # 312
HIGH_CARDS_PER_SHOE = 20 * DECKS  # tens, faces and aces: 120
MAX_HANDS = 4  # original hand plus at most three splits
MAX_UNITS = 8  # total stake units committed in one round
UNIT = 10  # tenths of a dollar in one $1 stake

ACE = 1
TEN = 10

# --------------------------------------------------------------------------
# Decision tables (brief, section 2).  Keys are player holdings, values are
# the set of dealer up cards (1 = ace ... 10 = ten-value) the action applies to.
# --------------------------------------------------------------------------
_ALL = frozenset(range(1, 11))


def _rng(lo: int, hi: int) -> frozenset:
    return frozenset(range(lo, hi + 1))


#: pair rank -> dealer up cards against which the pair is split
SPLIT_TABLE: dict[int, frozenset] = {
    1: _ALL,  # A,A   all, subject to limits
    2: _rng(2, 7),
    3: _rng(2, 7),
    4: _rng(5, 6),
    5: frozenset(),  # never
    6: _rng(2, 6),
    7: _rng(2, 7),
    8: _ALL,  # 8,8   all, subject to limits
    9: _rng(2, 6) | _rng(8, 9),
    10: frozenset(),  # never
}

#: hard total -> dealer up cards against which a two-card hand doubles
DOUBLE_HARD_TABLE: dict[int, frozenset] = {
    9: _rng(3, 6),
    10: _rng(2, 9),
    11: _rng(2, 10),
}

#: soft total -> dealer up cards against which a two-card hand doubles
DOUBLE_SOFT_TABLE: dict[int, frozenset] = {
    13: _rng(5, 6),
    14: _rng(5, 6),
    15: _rng(4, 6),
    16: _rng(4, 6),
    17: _rng(3, 6),
    18: _rng(3, 6),
}


def wants_split(pair_rank: int, up: int) -> bool:
    """Table lookup only; limits (hand cap, split aces, bankroll) are applied by the engine."""
    return up in SPLIT_TABLE[pair_rank]


def wants_double(total: int, soft: bool, up: int) -> bool:
    table = DOUBLE_SOFT_TABLE if soft else DOUBLE_HARD_TABLE
    return up in table.get(total, frozenset())


def wants_stand(total: int, soft: bool, up: int) -> bool:
    if soft:
        if total >= 19:
            return True
        return total == 18 and 2 <= up <= 8
    if total >= 17:
        return True
    if 13 <= total <= 16:
        return 2 <= up <= 6
    if total == 12:
        return 4 <= up <= 6
    return False


def hilo(rank: int) -> int:
    """Counting convention from the brief: +1 for 2-6, 0 for 7-9, -1 for ten-values and aces."""
    if 2 <= rank <= 6:
        return 1
    if rank == ACE or rank == TEN:
        return -1
    return 0


def selection_test(running_count: int, remaining_estimate: int, tc_threshold: int = 2) -> bool:
    """Exact integer selection test: true count >= threshold, no rounding.

    With the frozen threshold of 2 this is `52 * rc >= 2 * (312 - cards_used)`.
    """
    return 52 * running_count >= tc_threshold * remaining_estimate


HOLE_MODES = ("always", "when_played", "never")
ESTIMATORS = ("pool", "naive")


@dataclass(frozen=True)
class SimConfig:
    """One simulated condition.  The defaults are the reference model of the brief."""

    # ---- table rules -------------------------------------------------
    cut: int = 234  # shuffle before the next round once this many cards are used
    natural_payout_tenths: int = 15  # 15 = 3:2, 12 = 6:5 (net win on a $1 natural)
    dealer_hits_soft17: bool = False
    dealer_plays_when_all_bust: bool = True  # reference quirk
    burn_cards: int = 0  # cards discarded unseen after each shuffle
    other_seats: int = 0  # extra seats that always play the same tables

    # ---- what the observer can know ----------------------------------
    hole_visibility: str = "always"  # always | when_played | never
    miss_ppm: int = 0  # chance (parts per million) that a face-up card is not read
    miss_aware: bool = True  # the observer knows a card passed even when unread
    burn_count_known: bool = True  # the observer knows how many cards were burned
    estimator: str = "pool"  # how remaining cards are estimated (see observer.py)
    join_mid_shoe: bool = False  # session starts inside a shoe of unknown history

    # ---- participation ------------------------------------------------
    phantom_seat: bool = True  # reference: our seat is dealt every round
    no_mid_shoe_entry: bool = False
    tc_threshold: int = 2  # frozen by the experiment

    # ---- session ------------------------------------------------------
    start_balance_tenths: int = 1000
    target_wagers: int = 100
    max_observed: int = 0  # 0 = no cap (only allowed for the reference model)
    window: int = 100  # fixed-time comparison length in observed rounds

    def validate(self) -> None:
        if not (30 <= self.cut <= 260):
            raise ValueError("cut must be between 30 and 260 cards")
        if self.natural_payout_tenths not in (12, 15):
            raise ValueError("natural_payout_tenths must be 15 (3:2) or 12 (6:5)")
        if self.hole_visibility not in HOLE_MODES:
            raise ValueError(f"hole_visibility must be one of {HOLE_MODES}")
        if self.estimator not in ESTIMATORS:
            raise ValueError(f"estimator must be one of {ESTIMATORS}")
        if not (0 <= self.other_seats <= 6):
            raise ValueError("other_seats must be 0..6")
        if not (0 <= self.burn_cards <= 10):
            raise ValueError("burn_cards must be 0..10")
        if not (0 <= self.miss_ppm <= 1_000_000):
            raise ValueError("miss_ppm must be 0..1000000")
        if self.start_balance_tenths < 0 or self.target_wagers < 1 or self.window < 1:
            raise ValueError("bad session parameters")
        if self.max_observed == 0 and not self.is_reference_information_model():
            raise ValueError(
                "max_observed must be > 0 for any non-reference condition: a session "
                "that never qualifies would otherwise never end"
            )

    def is_reference_information_model(self) -> bool:
        """True when a session is guaranteed to keep qualifying (so no cap is needed)."""
        return (
            self.phantom_seat
            and not self.no_mid_shoe_entry
            and self.hole_visibility == "always"
            and self.miss_ppm == 0
            and self.cut >= 156
        )

    def miss_threshold(self) -> int:
        """32-bit threshold used by both engines: a card is missed when next32() < threshold."""
        return (self.miss_ppm << 32) // 1_000_000

    def to_dict(self) -> dict:
        return asdict(self)

    def core_args(self) -> list[str]:
        """key=value arguments understood by the compiled core."""
        out = []
        for f in fields(self):
            v = getattr(self, f.name)
            if isinstance(v, bool):
                v = int(v)
            out.append(f"{f.name}={v}")
        return out

    @staticmethod
    def from_dict(d: dict) -> "SimConfig":
        known = {f.name for f in fields(SimConfig)}
        unknown = set(d) - known
        if unknown:
            raise ValueError(f"unknown config keys: {sorted(unknown)}")
        cfg = SimConfig(**d)
        cfg.validate()
        return cfg


REFERENCE = SimConfig()


def strategy_fingerprint(tc_threshold: int = 2) -> dict:
    """Canonical description of the frozen strategy plus its SHA-256.

    The replay engine writes this before reading any recording, so a later
    change to a table or to the threshold is detectable.
    """
    spec = {
        "count": {"2-6": 1, "7-9": 0, "10,J,Q,K,A": -1},
        "selection": f"52*running_count >= {tc_threshold}*(312 - cards_accounted)",
        "tc_threshold": tc_threshold,
        "stake": "flat 1 unit on selected rounds, 0 otherwise",
        "max_hands": MAX_HANDS,
        "max_units": MAX_UNITS,
        "split": {str(k): sorted(v) for k, v in sorted(SPLIT_TABLE.items())},
        "double_hard": {str(k): sorted(v) for k, v in sorted(DOUBLE_HARD_TABLE.items())},
        "double_soft": {str(k): sorted(v) for k, v in sorted(DOUBLE_SOFT_TABLE.items())},
        "stand": {
            "hard": {str(t): [u for u in range(1, 11) if wants_stand(t, False, u)] for t in range(4, 22)},
            "soft": {str(t): [u for u in range(1, 11) if wants_stand(t, True, u)] for t in range(12, 22)},
        },
        "split_aces": "one card each, no resplit",
        "double_after_split": True,
    }
    blob = json.dumps(spec, sort_keys=True, separators=(",", ":")).encode()
    return {"spec": spec, "sha256": hashlib.sha256(blob).hexdigest()}
