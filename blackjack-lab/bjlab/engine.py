"""Readable reference engine: shoe, hand arithmetic and one round of play.

This is the executable specification.  The compiled core (core/bjcore.cpp)
implements the same rules for speed and is required by the tests to produce
identical rounds.  Nothing here looks at an observer or a balance: the engine
only knows the true cards.  What an observer may know is modelled separately
in observer.py.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .rules import (
    ACE,
    MAX_HANDS,
    MAX_UNITS,
    SHOE_SIZE,
    UNIT,
    SimConfig,
    wants_double,
    wants_split,
    wants_stand,
)

# Sorted six-deck composition: 24 of each rank 1..9 and 96 ten-value cards.
_SORTED_SHOE = bytes(min(10, 1 + j // 24) for j in range(SHOE_SIZE))


class ShoeExhausted(RuntimeError):
    pass


class Shoe:
    """Six decks dealt without replacement by a lazy Fisher-Yates shuffle.

    Card k of the shoe is fixed the moment it is drawn: position k is swapped
    with a uniformly chosen position in k..311.  This is an exact uniform
    shuffle, and it consumes one random number per card actually dealt.
    """

    __slots__ = ("cards", "used", "rng")

    def __init__(self, rng):
        self.rng = rng
        self.cards = bytearray(_SORTED_SHOE)
        self.used = 0

    def shuffle(self) -> None:
        self.cards[:] = _SORTED_SHOE
        self.used = 0

    def draw(self) -> int:
        i = self.used
        if i >= SHOE_SIZE:
            raise ShoeExhausted("shoe ran out of cards inside a round")
        j = i + self.rng.below(SHOE_SIZE - i)
        cards = self.cards
        cards[i], cards[j] = cards[j], cards[i]
        self.used = i + 1
        return cards[i]


class FixedShoe:
    """A shoe with a prescribed order, for tests and audits."""

    def __init__(self, cards):
        self.cards = bytearray(cards)
        self.used = 0

    def shuffle(self) -> None:
        raise ShoeExhausted("a FixedShoe cannot be reshuffled")

    def draw(self) -> int:
        if self.used >= len(self.cards):
            raise ShoeExhausted("fixed shoe ran out of cards")
        c = self.cards[self.used]
        self.used += 1
        return c


class ScriptedShoe:
    """A sequence of prescribed shoes; each shuffle() loads the next one.

    Lets a test drive a whole session (several shuffles) with known cards.
    """

    def __init__(self, shoes):
        self.queue = [bytes(s) for s in shoes]
        self.cards = bytearray()
        self.used = 0
        self.shuffles = 0

    def shuffle(self) -> None:
        if not self.queue:
            raise ShoeExhausted("no scripted shoe left")
        self.cards = bytearray(self.queue.pop(0))
        self.used = 0
        self.shuffles += 1

    def draw(self) -> int:
        if self.used >= len(self.cards):
            raise ShoeExhausted("scripted shoe ran out of cards")
        c = self.cards[self.used]
        self.used += 1
        return c


def hand_value(cards) -> tuple[int, bool]:
    """Return (best total, soft).  Soft means an ace is counted as 11 without busting."""
    hard = sum(cards)
    if ACE in cards and hard <= 11:
        return hard + 10, True
    return hard, False


def is_natural(c1: int, c2: int) -> bool:
    return c1 + c2 == 11 and (c1 == ACE or c2 == ACE)


@dataclass
class PlayedHand:
    hand_id: str  # "1" for the original hand; "1.1"/"1.2" after a split, and so on
    cards: list
    stake: int  # units: 1, or 2 after a double
    total: int = 0
    doubled: bool = False
    from_split: bool = False
    net_units: int = 0  # filled in at settlement


@dataclass
class SeatResult:
    net: int = 0  # tenths of a dollar
    committed: int = 0  # units staked in this round, including splits and doubles
    natural: bool = False  # original two-card 21
    natural_win: bool = False  # natural that beat a dealer without one
    blocked: bool = False  # a table action was refused because the balance could not cover it
    hands: list = field(default_factory=list)


@dataclass
class RoundResult:
    seats: list
    up: int
    hole: int
    dealer_cards: list  # up, hole, then any draws
    dealer_total: int
    dealer_natural: bool
    dealer_played: bool  # the dealer turned the hole card and drew to completion
    start_pos: int  # shoe.used before the first card
    hole_pos: int  # shoe index of the hole card
    end_pos: int  # shoe.used after the round
    events: list  # ordered trace, only when trace=True


class FrozenPolicy:
    """The experiment's decision tables.  The only policy the simulator ever uses."""

    split = staticmethod(wants_split)
    double = staticmethod(wants_double)
    stand = staticmethod(wants_stand)


FROZEN_POLICY = FrozenPolicy()


def _play_seat(seat_index, first, second, up, shoe, unit_cap, trace, events, policy=FROZEN_POLICY) -> SeatResult:
    """Play one seat's original hand and any split hands to completion.

    `policy` exists so the synthetic-recording generator can model a recorded
    player who does not follow the frozen tables.  Simulations never pass it.

    Split hands are played depth-first: the first hand of a split takes its
    second card and is finished (including its own re-splits) before the
    second hand receives another card.  `unit_cap` is the most units this
    seat may commit in the round: min(8, what its balance covers).
    """
    res = SeatResult()
    n_hands = 1
    n_doubles = 0
    pending = []  # stack of (card, hand_id) waiting for a second card
    cur = [first, second]
    cur_id = "1"
    from_split = False

    def can_add_unit() -> bool:
        return n_hands + n_doubles < unit_cap

    while True:
        hand = PlayedHand(cur_id, cur, 1, from_split=from_split)
        split_ace_hand = from_split and cur[0] == ACE
        if split_ace_hand:
            pass  # split aces get exactly one card; no decision is made
        else:
            did_split = False
            if cur[0] == cur[1] and policy.split(cur[0], up) and n_hands < MAX_HANDS:
                if can_add_unit():
                    n_hands += 1
                    if trace:
                        events.append(("action", seat_index, cur_id, "split"))
                    pending.append((cur[1], cur_id + ".2"))
                    card = shoe.draw()
                    cur = [cur[0], card]
                    cur_id = cur_id + ".1"
                    from_split = True
                    if trace:
                        events.append(("card", seat_index, cur_id, card))
                    did_split = True
                elif n_hands + n_doubles < MAX_UNITS:
                    res.blocked = True  # only the balance stood in the way
            if did_split:
                continue
            total, soft = hand_value(cur)
            want_double = policy.double(total, soft, up)
            if want_double and can_add_unit():
                n_doubles += 1
                hand.stake = 2
                hand.doubled = True
                card = shoe.draw()
                cur.append(card)
                if trace:
                    events.append(("action", seat_index, cur_id, "double"))
                    events.append(("card", seat_index, cur_id, card))
            else:
                if want_double and n_hands + n_doubles < MAX_UNITS:
                    res.blocked = True
                while True:
                    total, soft = hand_value(cur)
                    if total > 21 or policy.stand(total, soft, up):
                        if trace and total <= 21:
                            events.append(("action", seat_index, cur_id, "stand"))
                        break
                    card = shoe.draw()
                    cur.append(card)
                    if trace:
                        events.append(("action", seat_index, cur_id, "hit"))
                        events.append(("card", seat_index, cur_id, card))
        hand.total = hand_value(cur)[0]
        res.hands.append(hand)
        res.committed += hand.stake
        if not pending:
            break
        card0, cur_id = pending.pop()
        card = shoe.draw()
        cur = [card0, card]
        from_split = True
        if trace:
            events.append(("card", seat_index, cur_id, card))
    return res


def play_round(shoe, cfg: SimConfig, unit_caps, trace: bool = False, policies=None) -> RoundResult:
    """Deal and settle one round for len(unit_caps) seats.

    Deal order: every seat's first card, dealer up card, every seat's second
    card, dealer down card.  Naturals are resolved before any decision.
    `policies` (one per seat, None = frozen tables) is used only by the
    synthetic-recording generator.
    """
    n = len(unit_caps)
    if n < 1:
        raise ValueError("a round needs at least one seat")
    events = []
    start = shoe.used
    firsts = [shoe.draw() for _ in range(n)]
    up = shoe.draw()
    seconds = [shoe.draw() for _ in range(n)]
    hole_pos = shoe.used
    hole = shoe.draw()
    if trace:
        for s in range(n):
            events.append(("card", s, "1", firsts[s]))
        events.append(("up", up))
        for s in range(n):
            events.append(("card", s, "1", seconds[s]))
        events.append(("hole", hole))

    dealer = [up, hole]
    dealer_natural = is_natural(up, hole)
    dealer_played = False
    seats = []

    if dealer_natural:
        for s in range(n):
            nat = is_natural(firsts[s], seconds[s])
            r = SeatResult(net=0 if nat else -UNIT, committed=1, natural=nat)
            h = PlayedHand("1", [firsts[s], seconds[s]], 1, total=hand_value([firsts[s], seconds[s]])[0])
            h.net_units = 0 if nat else -1
            r.hands.append(h)
            seats.append(r)
    else:
        any_played = False
        any_live = False
        for s in range(n):
            if is_natural(firsts[s], seconds[s]):
                r = SeatResult(net=cfg.natural_payout_tenths, committed=1, natural=True, natural_win=True)
                r.hands.append(PlayedHand("1", [firsts[s], seconds[s]], 1, total=21))
            else:
                policy = policies[s] if policies and policies[s] is not None else FROZEN_POLICY
                r = _play_seat(s, firsts[s], seconds[s], up, shoe, unit_caps[s], trace, events, policy)
                any_played = True
                if any(h.total <= 21 for h in r.hands):
                    any_live = True
            seats.append(r)
        dealer_played = any_played and (cfg.dealer_plays_when_all_bust or any_live)
        if dealer_played:
            if trace:
                events.append(("reveal",))
            while True:
                total, soft = hand_value(dealer)
                if total > 17 or (total == 17 and not (soft and cfg.dealer_hits_soft17)):
                    break
                card = shoe.draw()
                dealer.append(card)
                if trace:
                    events.append(("dealer_card", card))
        dtotal = hand_value(dealer)[0]
        for r in seats:
            if r.natural_win:
                continue
            units = 0
            for h in r.hands:
                if h.total > 21:
                    h.net_units = -h.stake
                elif dtotal > 21 or h.total > dtotal:
                    h.net_units = h.stake
                elif h.total < dtotal:
                    h.net_units = -h.stake
                else:
                    h.net_units = 0
                units += h.net_units
            r.net = units * UNIT

    return RoundResult(
        seats=seats,
        up=up,
        hole=hole,
        dealer_cards=dealer,
        dealer_total=hand_value(dealer)[0],
        dealer_natural=dealer_natural,
        dealer_played=dealer_played,
        start_pos=start,
        hole_pos=hole_pos,
        end_pos=shoe.used,
        events=events,
    )


def hole_revealed(cfg: SimConfig, rr: RoundResult) -> bool:
    """Whether the dealer's down card becomes public knowledge in this round."""
    if cfg.hole_visibility == "always":
        return True
    if cfg.hole_visibility == "when_played":
        return rr.dealer_natural or rr.dealer_played
    return False
