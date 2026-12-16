"""Streaming replay of one table's recorded events.

`TableReplay.feed()` consumes events strictly in order.  The selection for a
round is taken inside the call that receives that round's `bet_close` event and
is appended to the decision log there and then, so it can only depend on events
that came earlier.  Tests check this by truncating and by mutating the future.

Knowledge is held in the same `Observer` the simulator uses.  A hidden card is
registered as "left the shoe, rank unknown"; its rank reaches the count only
through a later `reveal` event.  Missing cards are never filled in.

When the record cannot be trusted (rejected row, impossible order, shoe change
without a shuffle, a gap in the rounds) the engine stops scoring and waits for
the next witnessed shuffle.
"""
from __future__ import annotations

from ..observer import Observer
from ..rules import SHOE_SIZE
from .schema import BURN, DEALER, Event, rank_text
from .score import RoundData, evaluate_seat


class TableReplay:
    def __init__(
        self, source_id: str, table_id: str, *, seat: str = "1", rule_sets: dict | None = None,
        estimator: str = "pool", gap_policy: str = "skip", holdout: set | None = None,
        repeated_views: set | None = None, unlock_holdout: bool = False, audit_rounds: int = 0,
        on_decision=None,
    ):
        self.source_id = source_id
        self.table_id = table_id
        self.seat = seat
        self.rule_sets = rule_sets or {}
        self.gap_policy = gap_policy
        self.holdout = holdout or set()
        self.repeated_views = repeated_views or set()
        self.unlock_holdout = unlock_holdout
        self.on_decision = on_decision  # called with each decision the moment it is taken

        self.obs = Observer(estimator)
        self.mode = "live"  # live | sealed (reserved shoe) | skipped_view
        self.split = "exploration"
        self.lost = False  # record not trustworthy until the next shuffle
        self.shoe_id = None
        self.shoe_seq = 0
        self.shoe_key = None  # (source, table, shoe_id) of the current confirmed shoe
        self.last_ts = None
        self.last_round_id = None
        self.prev_round_in_shoe = None
        self.round: RoundData | None = None
        self.phase = "idle"  # idle | betting | dealing | settling
        self.decision = None
        self.card_ids: set = set()
        self.hidden: dict = {}  # card_id -> seat

        self.decisions: list = []
        self.rounds: list = []
        self.exclusions: list = []
        self.shoes: dict = {}  # shoe_key -> {"split", "first_ts", "last_ts", "rounds"}
        self.sealed_shoes = 0
        self.sealed_rounds = 0
        self.events_seen = 0
        self.unknown_time = [None, None]
        self.audit_left = audit_rounds
        self.audit: list = []
        self._audit_lines = None

    # ------------------------------------------------------------ plumbing
    def _exclude(self, ev: Event, reason: str, scope: str) -> None:
        self.exclusions.append({
            "source_id": self.source_id, "table_id": self.table_id, "shoe_id": self.shoe_id or "",
            "round_id": ev.round_id, "event_index": ev.event_index, "line": ev.line, "scope": scope, "reason": reason,
        })

    def _lose(self, ev: Event, reason: str) -> None:
        """Stop trusting the count until the next witnessed shuffle."""
        self._exclude(ev, reason, "rest of shoe")
        if self.round is not None:
            self._finish_round(ev, abandoned="record rejected inside the round")
        self.lost = True
        self.obs.mark_unknown()

    def _touch_time(self, ev: Event) -> None:
        if ev.ts is None:
            return
        if self.shoe_key is not None and self.shoe_key in self.shoes:
            info = self.shoes[self.shoe_key]
            if info["first_ts"] is None:
                info["first_ts"] = ev.ts
            info["last_ts"] = ev.ts
        else:
            if self.unknown_time[0] is None:
                self.unknown_time[0] = ev.ts
            self.unknown_time[1] = ev.ts

    # ------------------------------------------------------------- feeding
    def feed(self, ev: Event) -> None:
        self.events_seen += 1
        et = ev.event_type
        if et == "shuffle":
            self._on_shuffle(ev)
            return
        if self.mode == "sealed":
            if et == "bet_close":
                self.sealed_rounds += 1
            return  # reserved shoe: nothing is read, counted or decided
        if self.mode == "skipped_view":
            return
        if et == "_invalid":
            if not self.lost:
                self._lose(ev, ev.invalid_reason or "row rejected")
            return
        if self.lost:
            if et == "bet_close":
                self._record_unavailable(ev, "record rejected earlier in this shoe")
            return
        if ev.ts is not None:
            if self.last_ts is not None and ev.ts < self.last_ts - 1e-9:
                self._lose(ev, "timestamp earlier than the previous event")
                return
            self.last_ts = ev.ts
        if self.shoe_id is None:
            self.shoe_id = ev.shoe_id  # recording starts inside a shoe: boundary unknown
        elif ev.shoe_id != self.shoe_id:
            self._lose(ev, f"shoe_id changed from {self.shoe_id!r} to {ev.shoe_id!r} without a shuffle event")
            self.shoe_id = ev.shoe_id
            return
        self._touch_time(ev)

        if self.round is not None and ev.round_id is not None and ev.round_id != self.round.round_id:
            self._lose(ev, f"event for round {ev.round_id} while round {self.round.round_id} is still open")
            return
        getattr(self, "_on_" + et)(ev)

    def finish(self) -> None:
        """Call after the last event of the stream."""
        if self.round is not None:
            fake = Event(self.table_id, self.shoe_id or "", self.round.round_id, -1, "", None, "_end", "", "", None, None, "", self.source_id, "", "", -1)
            self._exclude(fake, "recording ends inside a round", "round")
            self._finish_round(fake, abandoned="recording ends inside the round")

    # -------------------------------------------------------------- events
    def _on_shuffle(self, ev: Event) -> None:
        if self.round is not None:
            self._exclude(ev, "shuffle while a round was still open", "round")
            self._finish_round(ev, abandoned="shuffle inside the round")
        backwards = ev.ts is not None and self.last_ts is not None and ev.ts < self.last_ts - 1e-9
        if ev.ts is not None and not backwards:
            self.last_ts = ev.ts
        self.lost = False
        self.shoe_id = ev.shoe_id
        self.shoe_seq += 1
        self.card_ids = set()
        self.hidden = {}
        self.prev_round_in_shoe = None
        key = (self.source_id, self.table_id, ev.shoe_id)
        self.shoe_key = None
        if key in self.repeated_views:
            self.mode = "skipped_view"
            return
        if key in self.holdout and not self.unlock_holdout:
            self.mode = "sealed"
            self.sealed_shoes += 1
            return
        self.mode = "live"
        self.split = "holdout" if key in self.holdout else "exploration"
        self.shoe_key = key
        self.shoes[key] = {"split": self.split, "first_ts": ev.ts, "last_ts": ev.ts, "rounds": 0, "shoe_seq": self.shoe_seq}
        self.obs.on_shuffle(0)
        if backwards:
            self._lose(ev, "shuffle timestamp earlier than the previous event")

    def _start_round(self, ev: Event) -> bool:
        if self.last_round_id is not None and ev.round_id <= self.last_round_id:
            self._lose(ev, f"round_id {ev.round_id} does not increase (previous {self.last_round_id})")
            return False
        if self.prev_round_in_shoe is not None and ev.round_id != self.prev_round_in_shoe + 1 and self.obs.confirmed:
            missing = ev.round_id - self.prev_round_in_shoe - 1
            if self.gap_policy == "skip":
                self._lose(ev, f"gap: {missing} round(s) missing before round {ev.round_id}")
                self.last_round_id = ev.round_id
                return False
            self._exclude(ev, f"gap: {missing} round(s) missing before round {ev.round_id}; unseen cards kept in the pool", "note")
        self.last_round_id = ev.round_id
        self.prev_round_in_shoe = ev.round_id
        self.round = RoundData(round_id=ev.round_id, rule_set=ev.rule_set)
        self.phase = "betting"
        self.decision = None
        return True

    def _on_wager(self, ev: Event) -> None:
        if self.round is None and not self._start_round(ev):
            return
        if self.phase != "betting":
            self._lose(ev, "wager after betting closed")
            return
        if ev.seat in self.round.wagers:
            self._lose(ev, f"second wager for seat {ev.seat} in one round")
            return
        self.round.wagers[ev.seat] = ev.amount
        if ev.rule_set:
            self.round.rule_set = ev.rule_set

    def _snapshot(self, ev: Event) -> dict:
        obs = self.obs
        confirmed = obs.confirmed
        selected = obs.selects()
        return {
            "source_id": self.source_id, "table_id": self.table_id, "shoe_id": self.shoe_id or "",
            "shoe_seq": self.shoe_seq, "round_id": ev.round_id, "event_index": ev.event_index,
            "timestamp": ev.timestamp, "ts": ev.ts, "split": self.split if confirmed else "exploration",
            "boundary": "confirmed" if confirmed else "unknown",
            "cards_seen": obs.seen, "cards_unseen_known": obs.unseen_known, "running_count": obs.running,
            "remaining_estimate": obs.remaining_estimate(),
            "true_count": round(obs.true_count(), 4) if confirmed and obs.remaining_estimate() > 0 else None,
            "p_high_model": round(obs.p_high_next(), 6) if confirmed and obs.seen < SHOE_SIZE else None,
            "selected": selected,
            "reason": "" if confirmed else "unknown shoe boundary: waiting for a confirmed shuffle",
        }

    def _record_unavailable(self, ev: Event, reason: str) -> None:
        d = self._snapshot(ev)
        d.update(selected=False, boundary="unknown", reason=reason, true_count=None, p_high_model=None)
        self.decisions.append(d)
        if self.on_decision:
            self.on_decision(d)

    def _on_bet_close(self, ev: Event) -> None:
        if self.round is None and not self._start_round(ev):
            if self.lost:
                self._record_unavailable(ev, "record rejected earlier in this shoe")
            return
        if self.phase != "betting":
            self._lose(ev, "second bet_close in one round")
            return
        if ev.rule_set:
            self.round.rule_set = ev.rule_set
        # ---- the decision: nothing after this event has been read yet ----
        self.decision = self._snapshot(ev)
        self.decisions.append(self.decision)
        if self.on_decision:
            self.on_decision(self.decision)
        self.phase = "dealing"
        if self.shoe_key in self.shoes:
            self.shoes[self.shoe_key]["rounds"] += 1
        if self.decision["selected"] and self.audit_left > 0:
            self.audit_left -= 1
            d = self.decision
            self._audit_lines = [
                f"table {self.table_id}  shoe {self.shoe_id}  round {ev.round_id}  ({ev.timestamp})",
                f"  BEFORE first card: running count {d['running_count']:+d}, cards seen {d['cards_seen']}, "
                f"unseen but gone {d['cards_unseen_known']}, remaining estimate {d['remaining_estimate']}",
                f"  test 52*{d['running_count']} = {52 * d['running_count']} >= 2*{d['remaining_estimate']} = "
                f"{2 * d['remaining_estimate']}  ->  SELECTED (true count {d['true_count']:+.2f})",
            ]

    def _need_dealing(self, ev: Event, what: str) -> bool:
        if self.round is None or self.phase not in ("dealing", "settling"):
            self._lose(ev, f"{what} before betting closed")
            return False
        return True

    def _new_card_id(self, ev: Event) -> bool:
        if ev.card_id in self.card_ids:
            self._lose(ev, f"duplicate card_id {ev.card_id!r} in one shoe")
            return False
        self.card_ids.add(ev.card_id)
        return True

    def _audit(self, text: str) -> None:
        if self._audit_lines is not None:
            self._audit_lines.append(f"  {text:<46} running count {self.obs.running:+d}, seen {self.obs.seen}, unseen {self.obs.unseen_known}")

    def _still_possible(self, ev: Event) -> bool:
        """After a card: can everything seen since the shuffle still come from one six-deck shoe?

        Looks only at cards already read.  When the answer is no, the count is
        dropped from this event on; decisions already logged are left alone.
        """
        why = self.obs.impossible()
        if why is None:
            return True
        self._lose(ev, f"impossible for one six-deck shoe ({why}); a shuffle was probably not recorded")
        return False

    def _on_visible_card(self, ev: Event) -> None:
        if ev.seat == BURN:
            if not self._new_card_id(ev):
                return
            self.obs.see(ev.rank)
            self._still_possible(ev)
            return
        if not self._need_dealing(ev, "card") or not self._new_card_id(ev):
            return
        if self.phase == "settling":
            self._lose(ev, "card dealt after settlement began")
            return
        self.obs.see(ev.rank)
        rnd = self.round
        if rnd.first_exposed is None:
            rnd.first_exposed = ev.rank
        if not self._still_possible(ev):
            return
        if ev.seat == DEALER:
            rnd.dealer_visible.append(ev.rank)
        else:
            rnd.seat_events.setdefault(ev.seat, []).append(("card", ev.hand_id, ev.rank))
        self._audit(f"visible  {ev.seat:<6} hand {ev.hand_id or '-':<5} {rank_text(ev.rank):>2}")

    def _on_hidden_card(self, ev: Event) -> None:
        if ev.seat != BURN and not self._need_dealing(ev, "card"):
            return
        if not self._new_card_id(ev):
            return
        self.obs.unseen()  # the card left the shoe; its rank is not known
        if not self._still_possible(ev):
            return
        self.hidden[ev.card_id] = ev.seat
        if ev.seat == DEALER and self.round is not None:
            self.round.hole_dealt = True
        self._audit(f"hidden   {ev.seat:<6} (rank not visible)")

    def _on_reveal(self, ev: Event) -> None:
        if ev.card_id not in self.hidden:
            self._lose(ev, f"reveal of card_id {ev.card_id!r} that is not a hidden card of this shoe")
            return
        seat = self.hidden.pop(ev.card_id)
        if seat == DEALER and (self.round is None or self.phase not in ("dealing", "settling")):
            self._lose(ev, "reveal outside a round")
            return
        self.obs.reveal(ev.rank)
        if not self._still_possible(ev):
            return
        if seat == DEALER and self.round is not None and self.round.hole_rank is None:
            self.round.hole_rank = ev.rank
        self._audit(f"reveal   {seat:<6} card {ev.card_id} is {rank_text(ev.rank)}")

    def _on_action(self, ev: Event) -> None:
        if not self._need_dealing(ev, "action"):
            return
        events = self.round.seat_events.get(ev.seat)
        if not events or len(events) < 2:
            self._lose(ev, f"action for seat {ev.seat} before it has two cards")
            return
        events.append(("action", ev.hand_id, ev.action))
        self._audit(f"action   {ev.seat:<6} hand {ev.hand_id:<5} {ev.action}")

    def _on_settlement(self, ev: Event) -> None:
        if not self._need_dealing(ev, "settlement"):
            return
        key = (ev.seat, ev.hand_id)
        if key in self.round.settlements:
            self._lose(ev, f"second settlement for seat {ev.seat} hand {ev.hand_id}")
            return
        if ev.seat not in self.round.seat_events:
            self._lose(ev, f"settlement for seat {ev.seat} that received no cards")
            return
        self.round.settlements[key] = ev.amount
        self.phase = "settling"
        self._audit(f"settle   {ev.seat:<6} hand {ev.hand_id:<5} {ev.amount:+g}")

    def _on_round_end(self, ev: Event) -> None:
        if not self._need_dealing(ev, "round_end"):
            return
        self.round.complete = True
        self._finish_round(ev)

    # ------------------------------------------------------------- scoring
    def _finish_round(self, ev: Event, abandoned: str | None = None) -> None:
        rnd, d = self.round, self.decision
        self.round = None
        self.phase = "idle"
        self.decision = None
        if d is None:
            self._audit_lines = None
            return  # the round never reached bet_close: nothing was decided
        rec = dict(d)
        rec["first_exposed_rank"] = rnd.first_exposed
        rec["first_exposed_high"] = None if rnd.first_exposed is None else rnd.first_exposed in (1, 10)
        rec["wager"] = rnd.wagers.get(self.seat)
        rec["rule_set"] = rnd.rule_set
        if abandoned:
            result = {"status": "unknown", "reason": "round_incomplete", "detail": abandoned, "net_tenths": None, "committed": None, "natural_win": False}
        elif d["boundary"] != "confirmed":
            result = {"status": "unknown", "reason": "unknown_shoe_boundary", "detail": "", "net_tenths": None, "committed": None, "natural_win": False}
        else:
            result = evaluate_seat(rnd, self.seat, self.rule_sets.get(rnd.rule_set))
        rec.update(seat_status=result["status"], seat_reason=result["reason"] or "", seat_detail=result["detail"],
                   net_tenths=result["net_tenths"], committed=result["committed"], natural_win=result["natural_win"])
        self.rounds.append(rec)
        if self._audit_lines is not None:
            obs = self.obs
            self._audit_lines.append(
                f"  AFTER settlement: running count {obs.running:+d}, cards seen {obs.seen}, unseen but gone {obs.unseen_known}"
            )
            if result["status"] == "scored":
                self._audit_lines.append(f"  recorded seat {self.seat}: supported by the record, net {result['net_tenths'] / 10:+.2f} per $1 stake")
            else:
                self._audit_lines.append(f"  recorded seat {self.seat}: outcome UNKNOWN ({result['reason']}: {result['detail']})")
            self.audit.append("\n".join(self._audit_lines))
            self._audit_lines = None
