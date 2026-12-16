"""Differential tests: three implementations must agree round for round.

  frozen C++ source  ==  compiled core  ==  Python engine     (reference rules)
  compiled core      ==  Python engine                        (every variant)

Random cards are generated with Python's `random` under fixed seeds, so the
tests are deterministic.
"""
import random
from dataclasses import replace

import numpy as np
import pytest

from bjlab import core
from bjlab.rng import PCG32
from bjlab.rules import REFERENCE
from bjlab.sim import run_sessions

from conftest import frozen_rounds, python_round

# Rank weights that make pairs, aces and small cards (long hands) common.
_WEIGHTS = {
    "uniform": [1] * 9 + [4],
    "pairs_low": [3, 6, 6, 3, 2, 3, 3, 4, 3, 3],
    "aces": [8, 1, 1, 1, 1, 2, 2, 2, 2, 4],
    "eights": [2, 1, 3, 1, 1, 1, 1, 9, 2, 4],
}


def _random_round(rng: random.Random, weights, length=44):
    """A card sequence long enough for any single-seat round, at most 24 of a rank."""
    while True:
        cards = rng.choices(range(1, 11), weights=weights, k=length)
        if all(cards.count(r) <= 24 for r in range(1, 10)):
            return cards


def _normalise(result):
    s = result["seats"][0]
    return (result["used"], s["net"], s["committed"], s["natural_win"])


def test_three_way_agreement_on_random_rounds(core_ok, oracle_exe):
    rng = random.Random(20240601)
    rounds = []
    for name, weights in _WEIGHTS.items():
        rounds += [_random_round(rng, weights) for _ in range(6000)]
    # every starting hand against every up card, several continuations each
    for p1 in range(1, 11):
        for p2 in range(1, 11):
            for up in range(1, 11):
                for _ in range(3):
                    tail = _random_round(rng, _WEIGHTS["pairs_low"], 40)
                    cards = [p1, up, p2] + tail
                    if all(cards.count(r) <= 24 for r in range(1, 10)):
                        rounds.append(cards)

    frozen = frozen_rounds(oracle_exe, rounds)
    compiled = core.run_rounds(REFERENCE, [((8,), c) for c in rounds])
    splits = doubles = naturals = four_hands = 0
    for cards, f, c in zip(rounds, frozen, compiled):
        p = python_round(cards)
        assert "error" not in f and "error" not in c and "error" not in p, cards
        assert p == c, cards
        assert _normalise(c) == (f["used"], f["net"], f["committed"], f["natural_win"]), cards
        hands = c["seats"][0]["hands"]
        if f["hands"]:  # the frozen program records no hand on a natural round
            assert hands == f["hands"], cards
        else:
            naturals += 1
        assert c["seats"][0]["committed"] <= 8 and not c["seats"][0]["blocked"]
        splits += len(hands) > 1
        four_hands += len(hands) == 4
        doubles += any(stake == 2 for _, stake in hands)
    # the sample really exercised the difficult paths
    assert len(rounds) > 26000 and splits > 2000 and doubles > 2000 and four_hands > 100 and naturals > 500


_VARIANT_CFGS = [
    replace(REFERENCE, other_seats=2, max_observed=10),
    replace(REFERENCE, other_seats=6, max_observed=10, dealer_hits_soft17=True),
    replace(REFERENCE, other_seats=1, max_observed=10, dealer_plays_when_all_bust=False, natural_payout_tenths=12),
    replace(REFERENCE, dealer_plays_when_all_bust=False, max_observed=10),
    replace(REFERENCE, dealer_hits_soft17=True),
]


@pytest.mark.parametrize("cfg", _VARIANT_CFGS, ids=lambda c: f"seats{c.other_seats}_h17{int(c.dealer_hits_soft17)}_stop{int(not c.dealer_plays_when_all_bust)}")
def test_core_equals_python_on_variant_rounds(core_ok, cfg):
    rng = random.Random(777 + cfg.other_seats)
    n_seats = 1 + cfg.other_seats
    rounds = []
    for _ in range(1500):
        weights = _WEIGHTS[rng.choice(list(_WEIGHTS))]
        cards = rng.choices(range(1, 11), weights=weights, k=30 + 28 * n_seats)
        caps = tuple(rng.choice([1, 1, 2, 3, 4, 8, 8, 8]) for _ in range(n_seats))
        rounds.append((caps, cards))
    compiled = core.run_rounds(cfg, rounds)
    blocked = 0
    for (caps, cards), c in zip(rounds, compiled):
        assert python_round(cards, caps, cfg) == c, (caps, cards)
        if "error" in c:
            continue  # both engines agree the prescribed cards ran out
        for cap, seat in zip(caps, c["seats"]):
            assert seat["committed"] <= cap  # a seat never stakes more than its balance covers
            blocked += seat["blocked"]
    assert blocked > 50


def test_rng_streams_identical(core_ok):
    state, seq = 12345678901234567, 987654321
    py = PCG32(state, seq)
    expected = [(py.next32(), py.below(312 - (i % 312))) for i in range(3000)]
    assert core.rng_vector(state, seq, 3000) == expected


def test_pcg32_matches_published_vector():
    # first outputs of the PCG32 demo: seed 42, stream 54
    rng = PCG32(42, 54)
    assert [rng.next32() for _ in range(6)] == [0xA15C02B7, 0x7B47F409, 0xBA1D3330, 0x83D2F293, 0xBFA4784B, 0xCBED606E]


_CAP = dict(max_observed=500)
SESSION_VARIANTS = {
    "reference": REFERENCE,
    "cut_halfway": replace(REFERENCE, cut=156),
    "six_to_five": replace(REFERENCE, natural_payout_tenths=12),
    "dealer_hits_soft17": replace(REFERENCE, dealer_hits_soft17=True),
    "dealer_stops_hole_when_played": replace(REFERENCE, dealer_plays_when_all_bust=False, hole_visibility="when_played", **_CAP),
    "hole_never_naive": replace(REFERENCE, hole_visibility="never", estimator="naive", **_CAP),
    "burn3_count_unknown": replace(REFERENCE, burn_cards=3, burn_count_known=False, **_CAP),
    "burn1_naive": replace(REFERENCE, burn_cards=1, estimator="naive", **_CAP),
    "miss10pct_aware_naive": replace(REFERENCE, miss_ppm=100000, estimator="naive", **_CAP),
    "miss10pct_unaware_pool": replace(REFERENCE, miss_ppm=100000, miss_aware=False, **_CAP),
    "miss_everything": replace(REFERENCE, miss_ppm=1_000_000, **_CAP),
    "four_other_seats_phantom": replace(REFERENCE, other_seats=4, **_CAP),
    "three_other_seats_real_entry": replace(REFERENCE, other_seats=3, phantom_seat=False, **_CAP),
    "realistic_combo": replace(
        REFERENCE, other_seats=6, phantom_seat=False, cut=156, natural_payout_tenths=12, burn_cards=1,
        hole_visibility="when_played", dealer_plays_when_all_bust=False, miss_ppm=20000, **_CAP),
    "no_mid_shoe_entry": replace(REFERENCE, no_mid_shoe_entry=True, other_seats=2, **_CAP),
    "empty_table": replace(REFERENCE, phantom_seat=False, **_CAP),
    "join_mid_shoe": replace(REFERENCE, join_mid_shoe=True, other_seats=2, **_CAP),
    "small_bankroll": replace(REFERENCE, start_balance_tenths=40, target_wagers=60, **_CAP),
    "tiny_bankroll_real_entry": replace(REFERENCE, start_balance_tenths=20, other_seats=2, phantom_seat=False, **_CAP),
}


@pytest.mark.parametrize("name", list(SESSION_VARIANTS))
def test_core_sessions_equal_python_sessions(core_ok, name):
    cfg = SESSION_VARIANTS[name]
    n, n_paths = 40, 8
    py_recs, py_paths = run_sessions(cfg, 4242, n, first=3, n_paths=n_paths)
    c_recs, c_paths, summary = core.run_sim(cfg, n, 4242, first=3, n_paths=n_paths, threads=3)
    assert np.array_equal(np.array(py_recs, dtype=np.int64), c_recs.astype(np.int64))
    for i in range(n_paths):
        row = list(c_paths[i])
        assert row[: len(py_paths[i])] == py_paths[i]
        assert all(v == core.PATH_EMPTY for v in row[len(py_paths[i]):])
    assert summary["sessions"] == n


def test_core_result_does_not_depend_on_thread_count_or_chunking(core_ok):
    cfg = replace(REFERENCE, other_seats=2, max_observed=400)
    a, _, _ = core.run_sim(cfg, 700, 99, threads=1)
    b, _, _ = core.run_sim(cfg, 700, 99, threads=4)
    c, _, _ = core.run_sim(cfg, 300, 99, first=400, threads=2)
    assert np.array_equal(a, b)
    assert np.array_equal(a[400:], c)
