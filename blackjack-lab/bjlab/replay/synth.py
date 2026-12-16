"""Synthetic recordings, clearly labelled, for demonstrating and testing the replay tool.

Every row carries a source_id that starts with "SYNTHETIC".  These files are
produced by this project's own simulator; a result measured on them says
something about the replay pipeline, never about a real table.

Profiles
--------
table_3seats      finite six-deck shoe, three seats following the frozen tables,
                  one unseen burn card, down card turned only when the dealer
                  plays, recording starts in the middle of a shoe
six_to_five       the same table paying 6:5 on naturals
negative_control  every round is dealt from a freshly shuffled shoe while the
                  record still claims ordinary shoes: the count carries no
                  information, so a sound pipeline must find no effect.  Some
                  claimed shoes end up showing more cards of a rank than one
                  shoe holds; the replay engine must notice and stop trusting
                  the count from that card on
sloppy_player     the recorded seat sometimes departs from the frozen tables and
                  sometimes sits out, which makes outcomes unobservable
"""
from __future__ import annotations

import csv
import hashlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..engine import Shoe, play_round
from ..rng import STREAM_AUX, STREAM_SHOE, session_rng
from ..rules import MAX_UNITS, SimConfig, wants_double, wants_split, wants_stand
from .schema import COLUMNS

PROFILES = {
    "table_3seats": dict(seats=3, cut=234, burn=1, rule_set="S17_3TO2_6D", payout=15, fresh_each_round=False, sloppy_ppm=0, sit_out_ppm=0),
    "six_to_five": dict(seats=3, cut=234, burn=1, rule_set="S17_6TO5_6D", payout=12, fresh_each_round=False, sloppy_ppm=0, sit_out_ppm=0),
    "negative_control": dict(seats=3, cut=234, burn=1, rule_set="S17_3TO2_6D", payout=15, fresh_each_round=True, sloppy_ppm=0, sit_out_ppm=0),
    "sloppy_player": dict(seats=3, cut=234, burn=1, rule_set="S17_3TO2_6D", payout=15, fresh_each_round=False, sloppy_ppm=120_000, sit_out_ppm=200_000),
}
# Negative control: where the record places its shuffle markers.  21 rounds is about what a real
# three-seat shoe lasts before the cut card, so each claimed shoe holds a believable number of cards.
ROUNDS_PER_CLAIMED_SHOE = 21
_TEN_LABELS = ("10", "J", "Q", "K")
_WAGERS = {1: 5.0}  # recorded seat stakes $5; scoring must normalise to $1


class SloppyPolicy:
    """A recorded player who misplays now and then (never used by the simulator)."""

    def __init__(self, rng, ppm: int):
        self.rng = rng
        self.ppm = ppm

    def _slip(self) -> bool:
        return self.rng.below(1_000_000) < self.ppm

    def split(self, rank, up):
        want = wants_split(rank, up)
        return (not want) if self._slip() else want

    def double(self, total, soft, up):
        want = wants_double(total, soft, up)
        return False if (want and self._slip()) else want

    def stand(self, total, soft, up):
        want = wants_stand(total, soft, up)
        if 12 <= total <= 17 and self._slip():
            return not want
        return want


def iter_synthetic_events(profile: str = "table_3seats", tables: int = 2, shoes: int = 3, seed: int = 7, start_mid_shoe: bool = True):
    """Yield event rows (dicts of strings) table by table, in event order."""
    if profile not in PROFILES:
        raise ValueError(f"unknown profile {profile!r}; choose from {', '.join(PROFILES)}")
    prof = PROFILES[profile]
    n_seats = prof["seats"]
    cfg = SimConfig(
        cut=prof["cut"], natural_payout_tenths=prof["payout"], dealer_plays_when_all_bust=False,
        other_seats=n_seats - 1, hole_visibility="when_played", burn_cards=prof["burn"], max_observed=1,
    )
    source_id = f"SYNTHETIC-{profile}-seed{seed}"
    base_time = datetime(2024, 3, 1, 18, 0, 0, tzinfo=timezone.utc)

    for t in range(tables):
        table_id = f"T{t + 1}"
        shoe = Shoe(session_rng(seed, t, STREAM_SHOE))
        aux = session_rng(seed, t, STREAM_AUX)
        clock = base_time + timedelta(seconds=41 * t)
        state = {"event_index": 0, "round_id": 0, "card_no": 0, "clock": clock}

        def row(event_type, shoe_id, round_id="", seat="", hand_id="", rank="", amount="", card_id="", action=""):
            state["event_index"] += 1
            state["clock"] += timedelta(seconds=1 + aux.below(4))
            return {
                "table_id": table_id, "shoe_id": shoe_id, "round_id": str(round_id), "event_index": str(state["event_index"]),
                "timestamp": state["clock"].strftime("%Y-%m-%dT%H:%M:%SZ"), "event_type": event_type, "seat": seat,
                "hand_id": hand_id, "visible_rank": rank, "amount": amount, "rule_set": prof["rule_set"],
                "source_id": source_id, "card_id": card_id, "action": action,
            }

        def label(rank: int) -> str:
            if rank == 1:
                return "A"
            if rank == 10:
                return _TEN_LABELS[aux.below(4)]
            return str(rank)

        def new_card(shoe_id: str) -> str:
            state["card_no"] += 1
            return f"{shoe_id}-c{state['card_no']}"

        def one_round(shoe_id: str):
            """Deal one round and yield its events."""
            state["round_id"] += 1
            rid = state["round_id"]
            sitting_out = prof["sit_out_ppm"] and aux.below(1_000_000) < prof["sit_out_ppm"]
            seats = [s for s in range(1, n_seats + 1) if not (s == 1 and sitting_out)]
            policies = [SloppyPolicy(aux, prof["sloppy_ppm"]) if (s == 1 and prof["sloppy_ppm"]) else None for s in seats]
            if prof["fresh_each_round"]:
                shoe.shuffle()  # silent: the record does not show it
            rr = play_round(shoe, cfg, [MAX_UNITS] * len(seats), trace=True, policies=policies)
            for s in seats:
                yield row("wager", shoe_id, rid, seat=str(s), hand_id="1", amount=f"{_WAGERS.get(s, 10.0):g}")
            yield row("bet_close", shoe_id, rid)
            hole_id = None
            for ev in rr.events:
                kind = ev[0]
                if kind == "card":
                    yield row("visible_card", shoe_id, rid, seat=str(seats[ev[1]]), hand_id=ev[2], rank=label(ev[3]), card_id=new_card(shoe_id))
                elif kind == "up":
                    yield row("visible_card", shoe_id, rid, seat="dealer", hand_id="1", rank=label(ev[1]), card_id=new_card(shoe_id))
                elif kind == "hole":
                    hole_id = new_card(shoe_id)
                    yield row("hidden_card", shoe_id, rid, seat="dealer", hand_id="1", card_id=hole_id)
                    if rr.dealer_natural:  # the dealer turns a natural at once
                        yield row("reveal", shoe_id, rid, seat="dealer", hand_id="1", rank=label(rr.hole), card_id=hole_id)
                elif kind == "action":
                    yield row("action", shoe_id, rid, seat=str(seats[ev[1]]), hand_id=ev[2], action=ev[3])
                elif kind == "reveal":
                    yield row("reveal", shoe_id, rid, seat="dealer", hand_id="1", rank=label(rr.hole), card_id=hole_id)
                elif kind == "dealer_card":
                    yield row("visible_card", shoe_id, rid, seat="dealer", hand_id="1", rank=label(ev[1]), card_id=new_card(shoe_id))
            for s, res in zip(seats, rr.seats):
                wager = _WAGERS.get(s, 10.0)
                for h in res.hands:
                    units = prof["payout"] / 10.0 if res.natural_win else h.net_units
                    yield row("settlement", shoe_id, rid, seat=str(s), hand_id=h.hand_id, amount=f"{units * wager:g}")
            yield row("round_end", shoe_id, rid)

        # ---- the recording begins somewhere inside a shoe nobody saw shuffled
        shoe.shuffle()
        for _ in range(prof["burn"]):
            shoe.draw()
        if start_mid_shoe:
            target = 40 + aux.below(120)
            while shoe.used < target:
                play_round(shoe, cfg, [MAX_UNITS] * n_seats)  # happened before the recording started
            shoe_id = f"{table_id}-S0"
            if prof["fresh_each_round"]:
                # every round reshuffles, so the cut is never reached: record a fixed stretch instead
                for _ in range(ROUNDS_PER_CLAIMED_SHOE // 2):
                    yield from one_round(shoe_id)
            else:
                while shoe.used < cfg.cut:
                    yield from one_round(shoe_id)

        for k in range(1, shoes + 1):
            shoe_id = f"{table_id}-S{k}"
            state["card_no"] = 0
            shoe.shuffle()
            yield row("shuffle", shoe_id)
            for _ in range(prof["burn"]):
                shoe.draw()
                yield row("hidden_card", shoe_id, seat="burn", card_id=new_card(shoe_id))
            if prof["fresh_each_round"]:
                for _ in range(ROUNDS_PER_CLAIMED_SHOE):
                    yield from one_round(shoe_id)
            else:
                while shoe.used < cfg.cut:
                    yield from one_round(shoe_id)


def rows_as_lines(rows):
    """(line number, row) pairs, as the importer expects."""
    return ((i, r) for i, r in enumerate(rows, start=2))


def write_synthetic_csv(path: Path, profile: str = "table_3seats", tables: int = 2, shoes: int = 3, seed: int = 7) -> dict:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    n = rounds = 0
    h = hashlib.sha256()
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        for r in iter_synthetic_events(profile, tables, shoes, seed):
            writer.writerow(r)
            n += 1
            rounds += r["event_type"] == "bet_close"
    h.update(path.read_bytes())
    return {
        "file": str(path), "profile": profile, "tables": tables, "shoes_per_table": shoes, "seed": seed,
        "rows": n, "rounds": rounds, "sha256": h.hexdigest(),
        "label": "SYNTHETIC - generated by bjlab's own simulator; not a recording of any real table",
    }
