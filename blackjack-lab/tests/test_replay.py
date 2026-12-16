"""Replay tool: validation, no look-ahead, hidden cards, scoring rules, holdout discipline.

All recordings here are synthetic and generated in memory.
"""
import copy
import hashlib
from pathlib import Path

import numpy as np
import pytest

from bjlab.replay.importer import ImportError_, build_streams, plan_holdout, read_events
from bjlab.replay.report import MIN_SHOES_FOR_INTERVAL, _STAT_KEYS, _bootstrap, analyse, load_rule_sets, replay_streams, run_replay
from bjlab.replay.schema import COLUMNS, RANKS, RowError, parse_row
from bjlab.replay.score import RoundData, dealer_followed_rules, evaluate_seat
from bjlab.replay.synth import PROFILES, iter_synthetic_events, rows_as_lines, write_synthetic_csv
from bjlab.rules import hilo, selection_test

ROOT = Path(__file__).resolve().parent.parent
RULES = load_rule_sets(None)


def synth(profile="table_3seats", tables=1, shoes=2, seed=11, **kw):
    return list(iter_synthetic_events(profile, tables, shoes, seed, **kw))


def replay(rows, holdout_fraction=0.0, unlock=True, **kw):
    imp = build_streams(rows_as_lines(rows), COLUMNS)
    raw = replay_streams(imp, rule_sets=RULES, holdout_fraction=holdout_fraction, unlock_holdout=unlock, **kw)
    return imp, raw


def renumber(rows):
    """Give rows fresh consecutive event_index values (after inserting or deleting rows)."""
    out = []
    for i, r in enumerate(rows, start=1):
        r = dict(r)
        r["event_index"] = str(i)
        out.append(r)
    return out


# ------------------------------------------------------------ the sample file


def test_sample_csv_is_reproducible_and_labelled(tmp_path):
    info = write_synthetic_csv(tmp_path / "again.csv")
    committed = ROOT / "data" / "sample_events.csv"
    assert hashlib.sha256(committed.read_bytes()).hexdigest() == info["sha256"]
    imp = read_events(committed)
    assert imp.rows_read == info["rows"] and not imp.rejections
    assert all(source.startswith("SYNTHETIC") for source, _table in imp.streams)


def test_header_must_contain_the_base_columns(tmp_path):
    bad = tmp_path / "bad.csv"
    bad.write_text("table_id,shoe_id,round_id\nT1,S1,1\n")
    with pytest.raises(ImportError_):
        read_events(bad)


# ------------------------------------------------- independent recomputation


def test_counts_and_selections_match_an_independent_recount():
    rows = synth(shoes=3)
    _imp, raw = replay(rows)
    # recount straight from the rows with a few lines of independent code
    rc = seen = 0
    confirmed = False
    expected = {}
    for r in rows:
        et = r["event_type"]
        if et == "shuffle":
            rc, seen, confirmed = 0, 0, True
        elif et in ("visible_card", "reveal"):
            rc += hilo(RANKS[r["visible_rank"]])
            seen += 1
        elif et == "bet_close" and confirmed:
            expected[int(r["round_id"])] = (rc, seen, selection_test(rc, 312 - seen))
    got = {d["round_id"]: (d["running_count"], d["cards_seen"], d["selected"]) for d in raw["decisions"] if d["boundary"] == "confirmed"}
    assert got == expected and len(expected) > 60
    assert any(sel for _rc, _seen, sel in expected.values())


def test_scored_results_equal_the_recorded_settlements():
    rows = synth(shoes=3)
    _imp, raw = replay(rows)
    per_round = {}
    for r in rows:
        if r["event_type"] == "settlement" and r["seat"] == "1":
            per_round[int(r["round_id"])] = per_round.get(int(r["round_id"]), 0.0) + float(r["amount"])
    confirmed = [r for r in raw["rounds"] if r["boundary"] == "confirmed"]
    assert confirmed and all(r["seat_status"] == "scored" for r in confirmed)  # the recorded seat follows the frozen tables
    for r in confirmed:
        assert r["wager"] == 5.0
        assert r["net_tenths"] == round(per_round[r["round_id"]] / 5.0 * 10)  # normalised to a $1 stake


def test_rounds_before_the_first_shuffle_are_observed_but_never_scored():
    rows = synth(shoes=1)
    first_shuffle = next(i for i, r in enumerate(rows) if r["event_type"] == "shuffle")
    assert first_shuffle > 0  # the recording starts inside a shoe
    _imp, raw = replay(rows)
    early = [d for d in raw["decisions"] if d["shoe_id"].endswith("-S0")]
    assert early and all(d["boundary"] == "unknown" and not d["selected"] for d in early)
    assert all(r["seat_status"] == "unknown" and r["seat_reason"] == "unknown_shoe_boundary" for r in raw["rounds"] if r["shoe_id"].endswith("-S0"))


# ------------------------------------------------ records no shoe could produce


def _missed_shuffle_rows():
    """Two real shoes recorded as one: the shuffle between them is missing from the record."""
    rows = synth(shoes=2, start_mid_shoe=False)
    second = [i for i, r in enumerate(rows) if r["event_type"] == "shuffle"][1]
    first_shoe = rows[0]["shoe_id"]
    out = []
    for r in rows[:second] + rows[second + 1:]:
        r = dict(r)
        if r["event_type"] != "hidden_card" or r["seat"] != "burn" or r["shoe_id"] == first_shoe:
            if r["shoe_id"] != first_shoe:
                r["card_id"] = ("x" + r["card_id"]) if r["card_id"] else ""
                r["shoe_id"] = first_shoe
            out.append(r)
    return renumber(out), second


def test_a_missed_shuffle_is_noticed_when_the_cards_become_impossible():
    rows, second = _missed_shuffle_rows()
    _imp, raw = replay(rows)
    stops = [e for e in raw["exclusions"] if e["reason"].startswith("impossible for one six-deck shoe")]
    assert len(stops) == 1 and stops[0]["scope"] == "rest of shoe"
    stop_at = stops[0]["event_index"]
    assert stop_at > second  # the first shoe on its own is a possible shoe
    # after the impossible card nothing is selected, scored or given a probability
    later = [d for d in raw["decisions"] if d["event_index"] > stop_at]
    assert later and all(d["boundary"] == "unknown" and not d["selected"] and d["p_high_model"] is None for d in later)
    assert all(r["seat_status"] != "scored" for r in raw["rounds"] if r["event_index"] > stop_at)
    # every logged number is finite: an impossible record never yields a not-a-number
    for d in raw["decisions"]:
        for key in ("true_count", "p_high_model"):
            assert d[key] is None or d[key] == d[key]


def test_noticing_an_impossible_shoe_never_rewrites_earlier_decisions():
    rows, _second = _missed_shuffle_rows()
    _imp, raw = replay(rows)
    stop_at = next(e["event_index"] for e in raw["exclusions"] if e["reason"].startswith("impossible"))
    # replaying only the part before the impossible card gives the very same decisions
    _imp2, before = replay(rows[: stop_at - 1])
    assert before["decisions"] == [d for d in raw["decisions"] if d["event_index"] < stop_at]
    assert before["decisions"] and not any(e["reason"].startswith("impossible") for e in before["exclusions"])


def test_a_genuine_shoe_never_trips_the_impossible_check():
    for seed in range(20, 26):
        _imp, raw = replay(synth(shoes=4, seed=seed))
        assert not raw["exclusions"]


def test_the_negative_control_is_flagged_but_never_yields_a_not_a_number():
    _imp, raw = replay(synth("negative_control", tables=2, shoes=30, seed=5))
    assert any(e["reason"].startswith("impossible") for e in raw["exclusions"])
    confirmed = [d for d in raw["decisions"] if d["boundary"] == "confirmed"]
    assert confirmed and all(d["p_high_model"] is not None and 0.0 <= d["p_high_model"] <= 1.0 for d in confirmed)
    assert all(d["remaining_estimate"] > 0 for d in confirmed)


# ------------------------------------------------------------ no look-ahead


def test_decision_is_emitted_while_its_own_bet_close_is_being_read():
    rows = synth(shoes=2)
    imp = build_streams(rows_as_lines(rows), COLUMNS)
    from bjlab.replay.engine import TableReplay

    (key, events), = imp.streams.items()
    current = {}
    seen_decisions = []

    def on_decision(d):
        assert d["event_index"] == current["index"]  # nothing later has been fed yet
        seen_decisions.append(d)

    tr = TableReplay(key[0], key[1], rule_sets=RULES, on_decision=on_decision)
    for ev in events:
        current["index"] = ev.event_index
        tr.feed(ev)
    assert len(seen_decisions) == sum(1 for r in rows if r["event_type"] == "bet_close")


@pytest.mark.parametrize("cut_at", [150, 600, 1100, 1500])
def test_truncating_the_file_does_not_change_earlier_decisions(cut_at):
    rows = synth(shoes=3)
    _i, full = replay(rows)
    _i, part = replay(rows[:cut_at])
    n = len(part["decisions"])
    assert 0 < n < len(full["decisions"])
    assert part["decisions"] == full["decisions"][:n]


def test_changing_a_future_card_does_not_change_earlier_decisions():
    rows = synth(shoes=3)
    _i, base = replay(rows)
    card_rows = [i for i, r in enumerate(rows) if r["event_type"] == "visible_card" and i > 300]
    rng = np.random.default_rng(5)
    for i in rng.choice(card_rows, size=25, replace=False):
        mutated = copy.deepcopy(rows)
        mutated[i]["visible_rank"] = "5" if mutated[i]["visible_rank"] in ("A", "10", "J", "Q", "K", "7", "8", "9") else "K"
        _i2, other = replay(mutated)
        boundary = int(rows[i]["event_index"])
        before = [d for d in base["decisions"] if d["event_index"] < boundary]
        after = [d for d in other["decisions"] if d["event_index"] < boundary]
        assert before == after and before


# ---------------------------------------------- hidden ranks and missing cards


def _mini(extra_before_round_2=(), reveal_hole=False):
    """Shuffle, one burn card, round 1 (player natural, dealer down card stays hidden), round 2."""
    base = dict(table_id="T", shoe_id="S1", rule_set="S17_3TO2_6D", source_id="SYNTHETIC-test", timestamp="")
    rows = []

    def add(event_type, round_id="", **kw):
        r = {c: "" for c in COLUMNS}
        r.update(base, event_type=event_type, round_id=str(round_id), **kw)
        rows.append(r)

    add("shuffle")
    add("hidden_card", seat="burn", card_id="b1")
    add("wager", 1, seat="1", hand_id="1", amount="1")
    add("bet_close", 1)
    add("visible_card", 1, seat="1", hand_id="1", visible_rank="A", card_id="c1")
    add("visible_card", 1, seat="dealer", hand_id="1", visible_rank="5", card_id="c2")
    add("visible_card", 1, seat="1", hand_id="1", visible_rank="K", card_id="c3")
    add("hidden_card", 1, seat="dealer", hand_id="1", card_id="c4")
    if reveal_hole:
        add("reveal", 1, seat="dealer", hand_id="1", visible_rank="6", card_id="c4")
    add("settlement", 1, seat="1", hand_id="1", amount="1.5")
    add("round_end", 1)
    for r in extra_before_round_2:
        rows.append(dict(base, **{c: "" for c in COLUMNS if c not in base}, **r))
    add("wager", 2, seat="1", hand_id="1", amount="1")
    add("bet_close", 2)
    add("visible_card", 2, seat="1", hand_id="1", visible_rank="9", card_id="c5")
    add("visible_card", 2, seat="dealer", hand_id="1", visible_rank="9", card_id="c6")
    add("visible_card", 2, seat="1", hand_id="1", visible_rank="8", card_id="c7")
    add("hidden_card", 2, seat="dealer", hand_id="1", card_id="c8")
    add("action", 2, seat="1", hand_id="1", action="stand")
    add("reveal", 2, seat="dealer", hand_id="1", visible_rank="8", card_id="c8")
    add("settlement", 2, seat="1", hand_id="1", amount="0")
    add("round_end", 2)
    return renumber(rows)


def test_hidden_cards_leave_the_shoe_but_not_the_count():
    _i, raw = replay(_mini())
    d1, d2 = raw["decisions"]
    assert (d1["cards_seen"], d1["cards_unseen_known"], d1["running_count"]) == (0, 1, 0)  # burn card only
    # after round 1: A(-1), 5(+1), K(-1) seen; burn card and unturned down card are unseen
    assert (d2["cards_seen"], d2["cards_unseen_known"], d2["running_count"]) == (3, 2, -1)
    assert d2["remaining_estimate"] == 312 - 3  # pool estimate: unseen cards stay in the pool
    # the player's natural is paid without the down card: supported by the record
    assert raw["rounds"][0]["seat_status"] == "unknown" or raw["rounds"][0]["net_tenths"] == 15


def test_a_reveal_adds_the_rank_exactly_once():
    _i, raw = replay(_mini(reveal_hole=True))
    d2 = raw["decisions"][1]
    assert (d2["cards_seen"], d2["cards_unseen_known"], d2["running_count"]) == (4, 1, 0)  # the 6 adds +1


def test_naive_estimator_uses_cards_physically_gone():
    _i, raw = replay(_mini(), estimator="naive")
    assert raw["decisions"][1]["remaining_estimate"] == 312 - 3 - 2


def test_a_hidden_card_row_must_not_carry_a_rank():
    row = {c: "" for c in COLUMNS}
    row.update(table_id="T", shoe_id="S", round_id="1", event_index="5", event_type="hidden_card", seat="dealer", hand_id="1", card_id="x", visible_rank="K")
    with pytest.raises(RowError):
        parse_row(row, 2)


# ------------------------------------------------------- rejection behaviour


_S1_ROUNDS = {}


def _first_shoe_rounds(shoes=2):
    """Round ids of the first confirmed shoe in the standard synthetic recording."""
    if shoes not in _S1_ROUNDS:
        _S1_ROUNDS[shoes] = {int(r["round_id"]) for r in synth(shoes=shoes) if r["event_type"] == "bet_close" and r["shoe_id"].endswith("-S1")}
    return _S1_ROUNDS[shoes]


def _lost_after(raw, round_id):
    """Every later round of that shoe was decided as 'not trustworthy, not selected'."""
    later = [d for d in raw["decisions"] if d["round_id"] > round_id and d["round_id"] in _first_shoe_rounds()]
    return later and all(d["boundary"] == "unknown" and not d["selected"] for d in later)


def _first_row(rows, **match):
    return next(i for i, r in enumerate(rows) if all(r[k] == v for k, v in match.items()))


def _round_in_first_shoe(rows, nth=5):
    start = _first_row(rows, event_type="shuffle")
    closes = [i for i, r in enumerate(rows) if r["event_type"] == "bet_close" and i > start]
    return int(rows[closes[nth]]["round_id"])


def test_duplicate_row_is_rejected_and_stops_scoring_until_the_next_shuffle():
    rows = synth(shoes=2)
    rid = _round_in_first_shoe(rows)
    i = _first_row(rows, event_type="visible_card", round_id=str(rid))
    dup = rows[:i + 1] + [dict(rows[i])] + rows[i + 1:]
    imp, raw = replay(dup)
    assert any("duplicate row" in r["reason"] for r in imp.rejections)
    assert _lost_after(raw, rid)
    second = [d for d in raw["decisions"] if d["shoe_id"].endswith("-S2")]
    assert second and all(d["boundary"] == "confirmed" for d in second)  # trust returns at the next shuffle


def test_duplicate_event_index_is_rejected():
    rows = synth(shoes=2)
    rid = _round_in_first_shoe(rows)
    i = _first_row(rows, event_type="visible_card", round_id=str(rid))
    clash = copy.deepcopy(rows)
    clash[i + 1]["event_index"] = clash[i]["event_index"]
    imp, raw = replay(clash)
    assert any("duplicate event_index" in r["reason"] for r in imp.rejections)
    assert _lost_after(raw, rid)


@pytest.mark.parametrize("fault,expect", [
    ("reveal_unknown", "not a hidden card"),
    ("card_before_close", "before betting closed"),
    ("time_backwards", "timestamp earlier"),
    ("shoe_changes", "without a shuffle"),
    ("duplicate_card_id", "duplicate card_id"),
    ("bad_rank", "row rejected"),
])
def test_inconsistent_records_are_rejected(fault, expect):
    rows = copy.deepcopy(synth(shoes=2))
    rid = _round_in_first_shoe(rows)
    close = _first_row(rows, event_type="bet_close", round_id=str(rid))
    card = _first_row(rows, event_type="visible_card", round_id=str(rid))
    if fault == "reveal_unknown":
        r = dict(rows[card], event_type="reveal", card_id="no-such-card")
        rows = renumber(rows[:card + 1] + [r] + rows[card + 1:])
    elif fault == "card_before_close":
        rows[close], rows[card] = dict(rows[card], event_index=rows[close]["event_index"]), dict(rows[close], event_index=rows[card]["event_index"])
    elif fault == "time_backwards":
        rows[card]["timestamp"] = "2020-01-01T00:00:00Z"
    elif fault == "shoe_changes":
        for r in rows[card:card + 40]:
            r["shoe_id"] = "other"
    elif fault == "duplicate_card_id":
        rows[card + 1]["card_id"] = rows[card]["card_id"]
    elif fault == "bad_rank":
        rows[card]["visible_rank"] = "Z"
    imp, raw = replay(rows)
    reasons = [e["reason"] for e in raw["exclusions"]] + [r["reason"] for r in imp.rejections]
    assert any(expect in reason for reason in reasons), reasons
    assert _lost_after(raw, rid)
    assert all(r["seat_status"] != "scored" for r in raw["rounds"] if r["round_id"] > rid and r["round_id"] in _first_shoe_rounds())


def test_missing_rounds_stop_scoring_unless_the_pool_policy_is_chosen():
    rows = synth(shoes=2)
    rid = _round_in_first_shoe(rows)
    gapped = renumber([r for r in rows if r["round_id"] != str(rid)])
    _i, strict = replay(gapped)  # default gap policy: skip
    assert any("gap" in e["reason"] for e in strict["exclusions"])
    assert _lost_after(strict, rid)
    _i, pooled = replay(gapped, gap_policy="pool")
    after = [d for d in pooled["decisions"] if d["round_id"] > rid and d["round_id"] in _first_shoe_rounds()]
    assert after and all(d["boundary"] == "confirmed" for d in after)
    assert any("kept in the pool" in e["reason"] for e in pooled["exclusions"])


def test_repeated_view_of_a_shoe_is_counted_once():
    rows = synth(shoes=2)
    second_view = [dict(r, source_id="SYNTHETIC-second-camera") for r in rows]
    imp, raw = replay(rows + second_view)
    assert len(imp.repeated_views) == 2
    _imp1, single = replay(rows)
    assert [r["net_tenths"] for r in raw["rounds"] if r["seat_status"] == "scored"] == [r["net_tenths"] for r in single["rounds"] if r["seat_status"] == "scored"]
    assert plan_holdout(imp, 0.5)["shoes_total"] == 2


# ----------------------------------------------------------- scoring rules


def _hand(cards_and_actions, up=10, hole=7, dealer_draws=(), settle=None, wager=1.0, rule="S17_3TO2_6D"):
    rnd = RoundData(round_id=1, rule_set=rule, complete=True)
    rnd.wagers["1"] = wager
    rnd.seat_events["1"] = list(cards_and_actions)
    rnd.dealer_visible = [up] + list(dealer_draws)
    rnd.hole_dealt = True
    rnd.hole_rank = hole
    for hand_id, amount in (settle or {}).items():
        rnd.settlements[("1", hand_id)] = amount
    return rnd


def test_recorded_play_that_follows_the_tables_is_scored():
    # 10,6 against a ten: the tables hit; 5 arrives -> 21; dealer 10+7 stands
    rnd = _hand([("card", "1", 10), ("card", "1", 6), ("action", "1", "hit"), ("card", "1", 5), ("action", "1", "stand")], settle={"1": 1.0})
    res = evaluate_seat(rnd, "1", RULES["S17_3TO2_6D"])
    assert res["status"] == "scored" and res["net_tenths"] == 10 and res["committed"] == 1


def test_standing_where_the_tables_hit_is_a_divergence():
    rnd = _hand([("card", "1", 10), ("card", "1", 6), ("action", "1", "stand")], settle={"1": -1.0})
    res = evaluate_seat(rnd, "1", RULES["S17_3TO2_6D"])
    assert res["status"] == "unknown" and res["reason"] == "divergence"


def test_hitting_where_the_tables_stand_is_a_divergence():
    rnd = _hand([("card", "1", 10), ("card", "1", 8), ("action", "1", "hit"), ("card", "1", 2)], settle={"1": 1.0})
    res = evaluate_seat(rnd, "1", RULES["S17_3TO2_6D"])
    assert res["status"] == "unknown" and res["reason"] == "divergence"


def test_doubling_instead_of_hitting_is_a_divergence_even_with_the_same_card():
    # hard 11 against an ace: the tables hit, the record shows a double
    rnd = _hand([("card", "1", 6), ("card", "1", 5), ("action", "1", "double"), ("card", "1", 10)], up=1, hole=7, settle={"1": 2.0})
    res = evaluate_seat(rnd, "1", RULES["S17_3TO2_6D"])
    assert res["status"] == "unknown" and res["reason"] == "divergence"


def test_split_hands_are_followed_hand_by_hand():
    events = [
        ("card", "1", 8), ("card", "1", 8), ("action", "1", "split"),
        ("card", "1.1", 3), ("action", "1.1", "double"), ("card", "1.1", 10),
        ("card", "1.2", 10), ("action", "1.2", "stand"),
    ]
    rnd = _hand(events, up=6, hole=10, dealer_draws=[10], settle={"1.1": 2.0, "1.2": 1.0})
    res = evaluate_seat(rnd, "1", RULES["S17_3TO2_6D"])
    assert res["status"] == "scored" and res["net_tenths"] == 30 and res["committed"] == 3


def test_payout_that_the_cards_do_not_support_is_unknown():
    rnd = _hand([("card", "1", 10), ("card", "1", 9), ("action", "1", "stand")], settle={"1": 2.0})
    assert evaluate_seat(rnd, "1", RULES["S17_3TO2_6D"])["reason"] == "payout_mismatch"
    rnd = _hand([("card", "1", 10), ("card", "1", 9), ("action", "1", "stand")], settle={})
    assert evaluate_seat(rnd, "1", RULES["S17_3TO2_6D"])["reason"] == "settlement_missing"


def test_natural_payout_follows_the_verified_rule_set():
    events = [("card", "1", 1), ("card", "1", 10)]
    three_two = _hand(events, up=5, hole=None, settle={"1": 7.5}, wager=5.0)
    three_two.hole_rank = None  # dealer never turned the down card
    assert evaluate_seat(three_two, "1", RULES["S17_3TO2_6D"])["net_tenths"] == 15
    assert evaluate_seat(three_two, "1", RULES["S17_6TO5_6D"])["reason"] == "payout_mismatch"
    six_five = _hand(events, up=5, hole=None, settle={"1": 6.0}, wager=5.0, rule="S17_6TO5_6D")
    six_five.hole_rank = None
    assert evaluate_seat(six_five, "1", RULES["S17_6TO5_6D"])["net_tenths"] == 12


def test_unverified_rules_or_missing_wager_give_unknown():
    rnd = _hand([("card", "1", 10), ("card", "1", 9), ("action", "1", "stand")], settle={"1": 1.0})
    assert evaluate_seat(rnd, "1", None)["reason"] == "rules_unverified"
    assert evaluate_seat(rnd, "1", dict(RULES["S17_3TO2_6D"], verified=False))["reason"] == "rules_unverified"
    assert evaluate_seat(rnd, "1", dict(RULES["S17_3TO2_6D"], decks=8))["reason"] == "rules_incompatible"
    assert evaluate_seat(rnd, "2", RULES["S17_3TO2_6D"])["reason"] == "seat_did_not_wager"


def test_live_hand_without_a_visible_dealer_hand_is_unknown():
    rnd = _hand([("card", "1", 10), ("card", "1", 9), ("action", "1", "stand")], settle={"1": 1.0})
    rnd.hole_rank = None
    assert evaluate_seat(rnd, "1", RULES["S17_3TO2_6D"])["reason"] == "payout_unsupported"


def test_dealer_draws_are_checked_against_the_rule_set():
    assert dealer_followed_rules([6, 1], hits_soft17=False)  # soft 17 stands
    assert not dealer_followed_rules([6, 1], hits_soft17=True)  # must draw under H17
    assert dealer_followed_rules([6, 1, 4], hits_soft17=True)
    assert not dealer_followed_rules([10, 7, 2], hits_soft17=False)  # drew on hard 17
    assert not dealer_followed_rules([10, 5], hits_soft17=False)  # stopped on 15
    rnd = _hand([("card", "1", 10), ("card", "1", 9), ("action", "1", "stand")], up=10, hole=7, dealer_draws=[2], settle={"1": 0.0})
    assert evaluate_seat(rnd, "1", RULES["S17_3TO2_6D"])["reason"] == "dealer_play_inconsistent"


def test_a_player_who_misplays_or_sits_out_produces_unknown_outcomes():
    rows = synth("sloppy_player", shoes=6, seed=3)
    _i, raw = replay(rows)
    confirmed = [r for r in raw["rounds"] if r["boundary"] == "confirmed"]
    reasons = {r["seat_reason"] for r in confirmed if r["seat_status"] == "unknown"}
    assert "divergence" in reasons and "seat_did_not_wager" in reasons
    assert any(r["seat_status"] == "scored" for r in confirmed)


@pytest.mark.parametrize("profile", list(PROFILES))
def test_every_profile_replays_without_rejections(profile):
    rows = synth(profile, shoes=2, seed=21)
    imp, raw = replay(rows)
    assert not imp.rejections
    if profile == "negative_control":
        # its claimed shoes are not real shoes; the only complaint allowed is that the cards became impossible
        assert all(e["reason"].startswith("impossible for one six-deck shoe") for e in raw["exclusions"])
    else:
        assert not raw["exclusions"]
    assert len(raw["decisions"]) == sum(1 for r in rows if r["event_type"] == "bet_close")


# --------------------------------------------------------- holdout discipline


def test_reserved_shoes_are_not_read_until_unlocked():
    rows = synth(tables=2, shoes=4, seed=9)
    _i, sealed = replay(rows, holdout_fraction=0.5, unlock=False)
    _i, opened = replay(rows, holdout_fraction=0.5, unlock=True)
    plan = sealed["plan"]
    assert plan["shoes_total"] == 8 and plan["shoes_holdout"] == 4 and plan["shoes_exploration"] == 4
    assert sealed["sealed_shoes"] == 4 and sealed["sealed_rounds"] > 0
    assert all(d["split"] == "exploration" for d in sealed["decisions"])
    # unlocking adds the reserved shoes and leaves every exploration decision exactly as it was
    assert [d for d in opened["decisions"] if d["split"] == "exploration"] == sealed["decisions"]
    assert any(d["split"] == "holdout" for d in opened["decisions"])
    # the reserved shoes are the chronologically latest ones
    first_ts = {k: v["first_ts"] for k, v in opened["shoes"].items()}
    explore = [first_ts[k] for k, v in opened["shoes"].items() if v["split"] == "exploration"]
    hold = [first_ts[k] for k, v in opened["shoes"].items() if v["split"] == "holdout"]
    assert max(explore) < min(hold)


def test_sealed_summary_reports_coverage_only():
    rows = synth(tables=1, shoes=4, seed=9)
    imp, raw = replay(rows, holdout_fraction=0.5, unlock=False)
    summary = analyse(raw, imp, unlock_holdout=False, n_boot=0)
    assert summary["holdout"]["status"] == "sealed"
    assert summary["data"]["holdout_shoes_left_sealed"] == 2 and summary["data"]["holdout_rounds_left_sealed"] > 0
    assert summary["exploration"]["coverage"]["shoes_with_confirmed_boundary"] == 2


def test_replay_command_writes_the_frozen_strategy_and_logs(tmp_path):
    csv_path = tmp_path / "rec.csv"
    write_synthetic_csv(csv_path, tables=1, shoes=2, seed=4)
    res = run_replay(csv_path, tmp_path / "out", audit=1, n_boot=50)
    for name in ("frozen_strategy.json", "decision_log.csv", "rounds.csv", "exclusions.csv", "summary.json", "manifest.json"):
        assert (tmp_path / "out" / name).exists(), name
    assert res["manifest"]["synthetic"] is True
    assert res["manifest"]["input_sha256"] == hashlib.sha256(csv_path.read_bytes()).hexdigest()
    lines = (tmp_path / "out" / "decision_log.csv").read_text().splitlines()
    assert len(lines) - 1 == res["summary"]["data"]["rounds_decided"]


# ---------------------------------------------------------------- resampling


def test_no_interval_is_reported_for_a_handful_of_shoes():
    per_shoe = np.ones((MIN_SHOES_FOR_INTERVAL - 1, len(_STAT_KEYS)))
    out = _bootstrap(per_shoe, 500, 1)
    assert all(v["lo"] is None and v["hi"] is None for v in out.values())


def test_shoe_bootstrap_covers_a_known_ratio():
    rng = np.random.default_rng(3)
    shoes = 400
    per_shoe = np.zeros((shoes, len(_STAT_KEYS)))
    col = {k: i for i, k in enumerate(_STAT_KEYS)}
    n = rng.integers(1, 8, size=shoes)
    per_shoe[:, col["n_sel"]] = n
    per_shoe[:, col["net_sel"]] = rng.normal(0.05 * n, np.sqrt(n) * 1.1)  # true mean 0.05 per wager
    out = _bootstrap(per_shoe, 1000, 7)["net_per_wager_selected"]
    assert out["lo"] < 0.05 < out["hi"]
    assert 0.03 < out["hi"] - out["lo"] < 0.4
