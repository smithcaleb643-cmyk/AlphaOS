"""What the observer may know, and when (brief sections 1, 4.1 and 4.2).

Sessions here run on scripted shoes so every card is known to the test.
Round templates (player, up, player, down, draws...):

  N = 9,9,8,8      player 17 v dealer 17, push      4 cards, count  0
  M = 7,6,6,1      player 13 v 6 stands, dealer A6  4 cards, count +1
  H = 10,10,10,10  player 20 v dealer 20, push      4 cards, count -4
  F = 9,7,9,9,8    player 18 v 7, dealer 16 draws 8 5 cards, count  0
"""
import random
from dataclasses import replace

import pytest

from bjlab.engine import ScriptedShoe
from bjlab.observer import Observer
from bjlab.rng import PCG32
from bjlab.rules import REFERENCE, SHOE_SIZE
from bjlab.sim import F_BROKE, F_INCOMPLETE, IDX, run_session_with_rngs

N = [9, 9, 8, 8]
M = [7, 6, 6, 1]
H = [10, 10, 10, 10]
F = [9, 7, 9, 9, 8]
FILL = [9, 9, 8, 8] * 80  # harmless pushes to keep a scripted shoe going


def run_scripted(shoes, cfg=REFERENCE, **kw):
    log = []
    shoe = ScriptedShoe(shoes)
    rec, path = run_session_with_rngs(
        cfg, None, PCG32(1, 1), PCG32(2, 2), PCG32(3, 3), want_path=True, decision_log=log, shoe=shoe, **kw
    )
    return rec, path, log


# ----------------------------------------------------------- observer unit


def test_observer_boundary_seven_fails_eight_passes():
    obs = Observer()
    obs.on_shuffle()
    for _ in range(7):
        obs.see(5)
    for _ in range(97):
        obs.see(8)
    assert obs.seen == 104 and obs.running == 7 and obs.remaining_estimate() == 208
    assert not obs.selects()  # +7 with four decks left fails
    obs2 = Observer()
    obs2.on_shuffle()
    for _ in range(8):
        obs2.see(5)
    for _ in range(96):
        obs2.see(8)
    assert obs2.running == 8 and obs2.remaining_estimate() == 208 and obs2.selects()


def test_observer_never_selects_before_a_confirmed_shuffle():
    obs = Observer()
    for _ in range(60):
        obs.see(3)  # a huge count, but nobody saw the shuffle
    assert not obs.selects()
    obs.on_shuffle()
    assert obs.running == 0 and not obs.selects()


def test_pool_and_naive_estimators():
    pool, naive = Observer("pool"), Observer("naive")
    for obs in (pool, naive):
        obs.on_shuffle(known_burn=1)
        for _ in range(50):
            obs.see(4)
        obs.unseen(3)
    assert pool.remaining_estimate() == SHOE_SIZE - 50
    assert naive.remaining_estimate() == SHOE_SIZE - 50 - 4
    assert abs(Observer().p_high_next() - 5 / 13) < 1e-12


# ------------------------------------------------- session-level boundaries


def test_exact_boundary_inside_a_session():
    # 26 four-card rounds use 104 cards.  Eight M rounds give +8, seven give +7.
    passes = M * 8 + N * 18 + N * 40
    fails = M * 7 + N * 19 + N * 40
    for shoe_cards, want in ((passes, True), (fails, False)):
        cfg = replace(REFERENCE, target_wagers=1, max_observed=27)
        rec, _path, log = run_scripted([shoe_cards], cfg)
        d = log[26]  # decision for the 27th round, taken with 104 cards used
        assert d["shoe_used"] == 104 and d["remaining_estimate"] == 208
        assert d["running_count"] == (8 if want else 7)
        assert d["flagged"] is want
        assert rec[IDX["scored"]] == (1 if want else 0)


def test_count_uses_completed_rounds_only_and_resets_at_the_shuffle():
    # shoe 1: 57 four-card rounds + one five-card round = 233 cards (below the cut), count +4
    # -> one more round is dealt from the same shoe with the count intact.
    shoe1 = M * 4 + N * 53 + F + N + FILL
    shoe2 = M * 30 + FILL
    cfg = replace(REFERENCE, target_wagers=500, max_observed=62)
    _rec, _path, log = run_scripted([shoe1, shoe2], cfg)
    assert log[0]["running_count"] == 0 and log[0]["shoe_used"] == 0 and not log[0]["flagged"]
    assert log[1]["running_count"] == 1  # only the completed first round is in the count
    d = log[58]  # 59th round: immediately before the cut
    assert d["shoe_used"] == 233 and d["running_count"] == 4 and d["remaining_estimate"] == 79
    assert d["flagged"]  # 52*4 = 208 >= 2*79 = 158
    after = log[59]  # that round used 4 cards -> 237 >= 234 -> shuffle, count reset
    assert after["shoe_used"] == 0 and after["running_count"] == 0 and not after["flagged"]
    assert log[60]["running_count"] == 1


def test_three_fails_four_passes_just_before_the_cut():
    shoe = M * 3 + N * 54 + F + N + FILL
    cfg = replace(REFERENCE, target_wagers=500, max_observed=59)
    _rec, _path, log = run_scripted([shoe], cfg)
    d = log[58]
    assert d["shoe_used"] == 233 and d["running_count"] == 3 and not d["flagged"]  # 156 < 158


def test_shuffle_exactly_at_the_cut():
    # 56 four-card rounds + two five-card rounds = 234 cards: the next round must come from a new shoe
    shoe1 = M * 10 + N * 46 + F + F + FILL
    shoe2 = FILL
    cfg = replace(REFERENCE, target_wagers=500, max_observed=59)
    _rec, _path, log = run_scripted([shoe1, shoe2], cfg)
    assert log[57]["shoe_used"] == 229 and log[57]["flagged"]
    assert log[58]["shoe_used"] == 0 and log[58]["running_count"] == 0 and not log[58]["flagged"]


def test_push_counts_as_a_played_round():
    # count +8 after 26 rounds, then a selected round that pushes (9,9,8,8)
    shoe = M * 8 + N * 18 + N + FILL
    cfg = replace(REFERENCE, target_wagers=1, max_observed=40)
    rec, path, _log = run_scripted([shoe], cfg)
    assert rec[IDX["scored"]] == 1 and rec[IDX["net"]] == 0 and rec[IDX["committed"]] == 1
    assert rec[IDX["observed"]] == 27 and path == [1000]
    assert rec[IDX["flags"]] == 0


def test_session_stops_below_one_dollar():
    # balance $1; first selected round loses (7,6 v dealer A6): balance 0 -> stop
    shoe = M * 8 + N * 18 + M + FILL
    cfg = replace(REFERENCE, start_balance_tenths=10, target_wagers=5, max_observed=200)
    rec, path, _log = run_scripted([shoe], cfg)
    assert path == [0] and rec[IDX["scored"]] == 1
    assert rec[IDX["flags"]] & F_BROKE and rec[IDX["flags"]] & F_INCOMPLETE
    assert rec[IDX["min_bal"]] == 0 and rec[IDX["observed"]] == 27


# ------------------------------------------------------- no look-ahead


def _random_shoe(rng):
    cards = [min(10, 1 + j // 24) for j in range(SHOE_SIZE)]
    rng.shuffle(cards)
    return cards


@pytest.mark.parametrize("seed", range(12))
def test_future_cards_never_change_an_earlier_selection(seed):
    rng = random.Random(1000 + seed)
    shoes = [_random_shoe(rng) for _ in range(5)]
    cfg = replace(REFERENCE, target_wagers=10_000, max_observed=140)
    _rec, _path, base = run_scripted(shoes, cfg)
    assert len(base) == 140

    for _trial in range(25):
        which = rng.randrange(3)
        pos = rng.randrange(0, 234)
        mutated = [list(s) for s in shoes]
        # change one future card to a rank of a different count class
        old = mutated[which][pos]
        mutated[which][pos] = 5 if old in (1, 10) or 7 <= old <= 9 else 10
        _r, _p, log = run_scripted(mutated, cfg)

        # every decision taken before that card left the shoe must be untouched
        shoe_no = -1
        for before, after in zip(base, log):
            if before["shoe_used"] == 0:
                shoe_no += 1
            taken_before_card = shoe_no < which or (shoe_no == which and before["shoe_used"] <= pos)
            if not taken_before_card:
                break
            assert before == after


def test_selection_is_decided_before_the_first_card_of_its_own_round():
    # two shoes identical up to round 27; the selected round's own cards differ
    a = M * 8 + N * 18 + [10, 10, 10, 10] + FILL
    b = M * 8 + N * 18 + [5, 5, 5, 5, 5, 5, 5, 5] + FILL
    cfg = replace(REFERENCE, target_wagers=1, max_observed=40)
    _ra, _pa, log_a = run_scripted([a], cfg)
    _rb, _pb, log_b = run_scripted([b], cfg)
    assert log_a[26] == log_b[26] and log_a[26]["flagged"]


# ------------------------------------------- hidden ranks stay out of the count


def test_unturned_down_card_never_enters_the_count():
    # round 1: player natural (A,10) against a 5 up; the dealer never turns the down card.
    def first_round(hole):
        return [1, 5, 10, hole] + N * 3 + FILL

    for mode, should_differ in (("when_played", False), ("never", False), ("always", True)):
        cfg = replace(REFERENCE, hole_visibility=mode, target_wagers=500, max_observed=3)
        _r1, _p1, log_low = run_scripted([first_round(6)], cfg)   # down card is a 6 (+1)
        _r2, _p2, log_mid = run_scripted([first_round(9)], cfg)   # down card is a 9 (0)
        low, mid = log_low[1], log_mid[1]
        if should_differ:
            assert low["running_count"] == mid["running_count"] + 1
            assert low["cards_seen"] == 4 and low["cards_unseen_known"] == 0
        else:
            assert low == mid  # the observer's knowledge is identical: the rank stayed hidden
            assert low["cards_seen"] == 3 and low["cards_unseen_known"] == 1
            assert low["running_count"] == -1  # A(-1) + 5(+1) + 10(-1)


def test_down_card_counted_once_the_dealer_turns_it():
    cfg = replace(REFERENCE, hole_visibility="when_played", target_wagers=500, max_observed=2)
    _r, _p, log = run_scripted([M + FILL], cfg)  # dealer plays A6: down card (ace) is turned
    assert log[1]["cards_seen"] == 4 and log[1]["running_count"] == 1 and log[1]["cards_unseen_known"] == 0


def test_burn_card_rank_never_enters_the_count():
    logs = []
    for burn in (2, 10):  # a low burn card and a high one
        cfg = replace(REFERENCE, burn_cards=1, target_wagers=500, max_observed=3)
        _r, _p, log = run_scripted([[burn] + M * 3 + FILL], cfg)
        logs.append(log)
    assert logs[0] == logs[1]
    assert logs[0][0]["cards_seen"] == 0 and logs[0][0]["cards_unseen_known"] == 1
    assert logs[0][0]["shoe_used"] == 1 and logs[0][1]["running_count"] == 1
    # with the count of burn cards unknown the observer does not even register it
    cfg = replace(REFERENCE, burn_cards=1, burn_count_known=False, target_wagers=500, max_observed=3)
    _r, _p, log = run_scripted([[2] + M * 3 + FILL], cfg)
    assert log[0]["cards_unseen_known"] == 0 and log[1]["running_count"] == 1


def test_missed_cards_never_enter_the_count():
    cfg = replace(REFERENCE, miss_ppm=1_000_000, target_wagers=500, max_observed=5)
    _r, _p, log = run_scripted([M * 5 + FILL], cfg)
    assert all(d["running_count"] == 0 and d["cards_seen"] == 0 for d in log)
    assert log[4]["cards_unseen_known"] == 16  # aware: four rounds of four cards passed unread
    cfg = replace(cfg, miss_aware=False)
    _r, _p, log = run_scripted([M * 5 + FILL], cfg)
    assert log[4]["cards_unseen_known"] == 0 and log[4]["remaining_estimate"] == SHOE_SIZE


def test_naive_estimator_selects_where_pool_does_not():
    # 100 hidden cards and a running count of +7 over 104 seen cards:
    # pool: remaining 208 -> fails;  naive: remaining 108 -> passes.
    pool, naive = Observer("pool"), Observer("naive")
    for obs in (pool, naive):
        obs.on_shuffle()
        for _ in range(7):
            obs.see(4)
        for _ in range(97):
            obs.see(8)
        obs.unseen(100)
    assert not pool.selects() and naive.selects()


def test_mid_shoe_join_waits_for_a_confirmed_shuffle():
    # joining inside a shoe: the remainder of that shoe is observed but never scored
    shoe1 = M * 40 + N * 30 + FILL  # the count would be enormous, but its history is unknown
    shoe2 = M * 8 + N * 18 + N + FILL
    cfg = replace(REFERENCE, join_mid_shoe=True, target_wagers=1, max_observed=400)
    rec, _path, log = run_scripted([shoe1, shoe2], cfg)
    first_confirmed = next(i for i, d in enumerate(log) if d["confirmed"])
    assert first_confirmed > 0 and log[first_confirmed]["shoe_used"] == 0
    assert all(not d["flagged"] for d in log[:first_confirmed])
    assert rec[IDX["unknown_rounds"]] == first_confirmed
    assert rec[IDX["scored"]] == 1
