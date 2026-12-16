"""Event CSV schema for completed recordings (see docs/EVENT_SCHEMA.md).

The first twelve columns are the header suggested in the brief.  Two columns
are added:

  card_id  a stable identifier for one physical card inside a shoe.  A `reveal`
           row carries the card_id of the `hidden_card` row it turns over.
  action   for event_type=action: hit, stand, double or split.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

BASE_COLUMNS = [
    "table_id", "shoe_id", "round_id", "event_index", "timestamp", "event_type",
    "seat", "hand_id", "visible_rank", "amount", "rule_set", "source_id",
]
EXTRA_COLUMNS = ["card_id", "action"]
COLUMNS = BASE_COLUMNS + EXTRA_COLUMNS

EVENT_TYPES = (
    "shuffle",  # a shuffle was witnessed: confirmed shoe boundary
    "wager",  # a seat's initial stake, before betting closes
    "bet_close",  # betting closed: the selection decision is taken here
    "visible_card",  # a card dealt face up
    "hidden_card",  # a card dealt face down or burned: no rank
    "reveal",  # a hidden card turned face up (links by card_id)
    "action",  # a player decision
    "settlement",  # net result of one hand
    "round_end",  # the round is complete
)
ACTIONS = ("hit", "stand", "double", "split")

RANKS = {"A": 1, "2": 2, "3": 3, "4": 4, "5": 5, "6": 6, "7": 7, "8": 8, "9": 9, "10": 10, "T": 10, "J": 10, "Q": 10, "K": 10}
RANK_LABEL = {1: "A", 10: "10"}

DEALER = "dealer"
BURN = "burn"


class RowError(ValueError):
    pass


@dataclass
class Event:
    table_id: str
    shoe_id: str
    round_id: int | None
    event_index: int
    timestamp: str
    ts: float | None  # seconds since the epoch, when a timestamp was given
    event_type: str
    seat: str
    hand_id: str
    rank: int | None  # 1..10, None when no rank is visible
    amount: float | None
    rule_set: str
    source_id: str
    card_id: str
    action: str
    line: int  # line number in the source file, for audit
    invalid_reason: str | None = None  # set by the importer for rejected rows

    def key(self):
        return (self.source_id, self.table_id)


def parse_timestamp(text: str) -> float | None:
    text = text.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError as exc:
        raise RowError(f"bad timestamp {text!r}") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def parse_row(row: dict, line: int) -> Event:
    """Validate one CSV row on its own.  Ordering is checked later by the replay engine."""

    def get(name: str) -> str:
        v = row.get(name)
        return v.strip() if isinstance(v, str) else ""

    etype = get("event_type")
    if etype not in EVENT_TYPES:
        raise RowError(f"unknown event_type {etype!r}")
    table_id = get("table_id")
    if not table_id:
        raise RowError("missing table_id")
    try:
        event_index = int(get("event_index"))
    except ValueError as exc:
        raise RowError(f"event_index is not an integer: {get('event_index')!r}") from exc
    round_text = get("round_id")
    round_id = None
    if round_text:
        try:
            round_id = int(round_text)
        except ValueError as exc:
            raise RowError(f"round_id is not an integer: {round_text!r}") from exc

    seat, hand_id, rank_text, card_id, action = get("seat"), get("hand_id"), get("visible_rank").upper(), get("card_id"), get("action").lower()
    rank = None
    amount = None

    in_round = etype in ("wager", "bet_close", "action", "reveal", "settlement", "round_end")
    if in_round and round_id is None:
        raise RowError(f"{etype} needs a round_id")
    if etype in ("visible_card", "hidden_card") and seat != BURN and round_id is None:
        raise RowError(f"{etype} needs a round_id")
    if etype == "shuffle" and not get("shoe_id"):
        raise RowError("shuffle needs a shoe_id")

    if etype in ("visible_card", "reveal"):
        if rank_text not in RANKS:
            raise RowError(f"{etype} needs a visible_rank, got {rank_text!r}")
        rank = RANKS[rank_text]
    elif rank_text:
        raise RowError(f"{etype} must not carry a visible_rank")  # a hidden card with a rank is a leak
    if etype in ("visible_card", "hidden_card", "reveal") and not card_id:
        raise RowError(f"{etype} needs a card_id")
    if etype in ("visible_card", "hidden_card"):
        if not seat:
            raise RowError(f"{etype} needs a seat")
        if seat not in (DEALER, BURN) and not hand_id:
            raise RowError(f"{etype} for a player needs a hand_id")
    if etype == "action":
        if action not in ACTIONS:
            raise RowError(f"unknown action {action!r}")
        if not seat or seat in (DEALER, BURN) or not hand_id:
            raise RowError("action needs a player seat and a hand_id")
    if etype in ("wager", "settlement"):
        try:
            amount = float(get("amount"))
        except ValueError as exc:
            raise RowError(f"{etype} needs a numeric amount") from exc
        if not seat or seat in (DEALER, BURN):
            raise RowError(f"{etype} needs a player seat")
        if etype == "wager" and amount <= 0:
            raise RowError("wager must be positive")
        if etype == "settlement" and not hand_id:
            raise RowError("settlement needs a hand_id")

    return Event(
        table_id=table_id, shoe_id=get("shoe_id"), round_id=round_id, event_index=event_index,
        timestamp=get("timestamp"), ts=parse_timestamp(get("timestamp")), event_type=etype, seat=seat,
        hand_id=hand_id, rank=rank, amount=amount, rule_set=get("rule_set"), source_id=get("source_id"),
        card_id=card_id, action=action, line=line,
    )


def rank_text(rank: int) -> str:
    return RANK_LABEL.get(rank, str(rank))
