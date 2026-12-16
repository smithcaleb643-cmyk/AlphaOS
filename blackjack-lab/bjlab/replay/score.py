"""Decide whether a recorded seat's result may stand in for the frozen strategy.

A recorded result is used only when the record itself supports it:

  * the seat placed a wager in that round,
  * every recorded decision is the one the frozen tables make with the same
    cards (otherwise the strategy would have drawn different cards),
  * the dealer's play and every payout agree with a verified rule set.

When any of these fails the outcome is *unknown*.  It is never reconstructed
from the next recorded cards.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..engine import ShoeExhausted, _play_seat, hand_value, is_natural
from ..rules import MAX_UNITS, UNIT


@dataclass
class RoundData:
    round_id: int
    wagers: dict = field(default_factory=dict)  # seat -> amount
    seat_events: dict = field(default_factory=dict)  # seat -> [("card"|"action", hand_id, value), ...]
    dealer_visible: list = field(default_factory=list)  # ranks dealt face up to the dealer, in order
    hole_dealt: bool = False
    hole_rank: int | None = None  # set when the down card is turned
    settlements: dict = field(default_factory=dict)  # (seat, hand_id) -> amount
    first_exposed: int | None = None
    rule_set: str = ""
    complete: bool = False

    def dealer_cards(self):
        """The dealer's full hand, or None when the down card was never turned."""
        if not self.dealer_visible:
            return None
        if self.hole_dealt:
            if self.hole_rank is None:
                return None
            return [self.dealer_visible[0], self.hole_rank] + self.dealer_visible[1:]
        return list(self.dealer_visible) if len(self.dealer_visible) >= 2 else None


class _Feed:
    """Serves the recorded cards of one seat to the frozen tables, in recorded order."""

    def __init__(self, cards):
        self.cards = cards
        self.used = 0

    def draw(self) -> int:
        if self.used >= len(self.cards):
            raise ShoeExhausted("recorded cards exhausted")
        c = self.cards[self.used]
        self.used += 1
        return c


def dealer_followed_rules(cards, hits_soft17: bool) -> bool:
    for k in range(2, len(cards) + 1):
        total, soft = hand_value(cards[:k])
        must_draw = total < 17 or (total == 17 and soft and hits_soft17)
        if k < len(cards) and not must_draw:
            return False  # drew a card the rules forbid
        if k == len(cards) and must_draw:
            return False  # stopped where the rules require a card
    return True


def _unknown(reason: str, detail: str = "") -> dict:
    return {"status": "unknown", "reason": reason, "detail": detail, "net_tenths": None, "committed": None, "natural_win": False}


def evaluate_seat(rnd: RoundData, seat: str, ruleset: dict | None, unit_cap: int = MAX_UNITS) -> dict:
    """Return {"status": "scored"|"unknown", "reason", "net_tenths", "committed", "natural_win"}.

    net_tenths is for a flat $1 initial stake, whatever the recorded stake was.
    """
    wager = rnd.wagers.get(seat)
    if not wager:
        return _unknown("seat_did_not_wager", "the strategy would have to change seating")
    if not rnd.complete:
        return _unknown("round_incomplete", "no round_end event")
    if ruleset is None:
        return _unknown("rules_unverified", f"rule set {rnd.rule_set!r} is not in the verified list")
    if not ruleset.get("verified", False):
        return _unknown("rules_unverified", f"rule set {rnd.rule_set!r} is listed but not marked verified")
    if ruleset.get("decks") != 6:
        return _unknown("rules_incompatible", "the frozen selection test is defined for six decks")
    events = rnd.seat_events.get(seat, [])
    if len(events) < 2 or not rnd.dealer_visible:
        return _unknown("round_incomplete", "initial cards missing")
    if events[0][0] != "card" or events[1][0] != "card" or events[0][1] != "1" or events[1][1] != "1":
        return _unknown("record_inconsistent", "the first two events of the seat are not its initial cards")
    c1, c2 = events[0][2], events[1][2]
    rest = events[2:]
    up = rnd.dealer_visible[0]
    dealer = rnd.dealer_cards()
    payout = ruleset["natural_payout_tenths"]

    player_nat = is_natural(c1, c2)
    dealer_nat = dealer is not None and is_natural(dealer[0], dealer[1])
    natural_win = False
    if player_nat or dealer_nat:
        if any(not (kind == "action" and value == "stand") for kind, _h, value in rest):
            return _unknown("divergence", "cards or actions recorded after a natural")
        if player_nat and dealer_nat:
            expected = {"1": 0}
        elif player_nat:
            expected = {"1": payout}
            natural_win = True
        else:
            expected = {"1": -UNIT}
        committed = 1
    else:
        feed = _Feed([value for kind, _h, value in rest if kind == "card"])
        trace = []
        try:
            res = _play_seat(0, c1, c2, up, feed, unit_cap, True, trace)
        except ShoeExhausted:
            return _unknown("divergence", "the frozen tables draw a card the recorded player did not take")
        if feed.used != len(feed.cards):
            return _unknown("divergence", "the recorded player took a card the frozen tables do not take")
        frozen_seq = [(e[0], e[2], e[3]) for e in trace if not (e[0] == "action" and e[3] == "stand")]
        recorded_seq = [e for e in rest if not (e[0] == "action" and e[2] == "stand")]
        if frozen_seq != recorded_seq:
            return _unknown("divergence", "recorded decisions differ from the frozen tables")
        dtotal = None
        if any(h.total <= 21 for h in res.hands):
            if dealer is None:
                return _unknown("payout_unsupported", "a live hand was settled but the dealer's hand is not on record")
            if not dealer_followed_rules(dealer, bool(ruleset.get("dealer_hits_soft17", False))):
                return _unknown("dealer_play_inconsistent", "the dealer's draws do not follow the stated rule set")
            dtotal = hand_value(dealer)[0]
        expected = {}
        for h in res.hands:
            if h.total > 21:
                units = -h.stake
            elif dtotal > 21 or h.total > dtotal:
                units = h.stake
            elif h.total < dtotal:
                units = -h.stake
            else:
                units = 0
            expected[h.hand_id] = units * UNIT
        committed = res.committed

    recorded_hands = {hand for (s, hand) in rnd.settlements if s == seat}
    if recorded_hands != set(expected):
        missing = sorted(set(expected) - recorded_hands)
        if missing:
            return _unknown("settlement_missing", f"no settlement for hand(s) {', '.join(missing)}")
        return _unknown("payout_mismatch", "settlement recorded for a hand the cards do not produce")
    for hand_id, tenths in expected.items():
        recorded = rnd.settlements[(seat, hand_id)]
        if abs(recorded / wager * UNIT - tenths) > 1e-6:
            return _unknown("payout_mismatch", f"hand {hand_id}: recorded {recorded:+g} on a {wager:g} stake, rules give {tenths / UNIT:+g} per unit")
    return {
        "status": "scored", "reason": None, "detail": "", "net_tenths": int(sum(expected.values())),
        "committed": committed, "natural_win": natural_win,
    }
