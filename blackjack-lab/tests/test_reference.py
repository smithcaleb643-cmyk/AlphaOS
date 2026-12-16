"""Reproduction of the frozen experiment.

1. Shared cards: the independent core, driven by the frozen program's random
   streams, must reproduce the frozen program's output rows exactly.
2. Independent randomness: with its own generator the core must agree with the
   benchmark statistically.
3. Exact probability identities that do not depend on any benchmark.
"""
import hashlib
import math
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from bjlab import core
from bjlab.engine import Shoe, is_natural, play_round
from bjlab.reference import BENCHMARK, FROZEN_SOURCE_SHA256, frozen_rows, model_columns, rows_from_refstream
from bjlab.rng import session_rng
from bjlab.rules import REFERENCE
from bjlab.sim import IDX

ROOT = Path(__file__).resolve().parent.parent


def _assert_rows_equal(mine, frozen):
    for key, want in frozen.items():
        got = mine[key]
        assert got[:6] == want[:6], key  # n, observed, ahead, behind, <=90, <1: exact integers
        assert math.isclose(got[6], want[6], rel_tol=1e-9), key  # sum of balances
        assert math.isclose(got[7], want[7], rel_tol=1e-9), key  # sum of squared balances


def test_frozen_source_is_unmodified():
    """reference/equal.cpp is the brief's appendix, byte for byte."""
    digest = hashlib.sha256((ROOT / "reference" / "equal.cpp").read_bytes()).hexdigest()
    assert digest == FROZEN_SOURCE_SHA256


def test_fixture_reproduces_the_benchmark_table():
    """The saved output of the frozen program gives the brief's table to the printed precision."""
    rows = frozen_rows()
    assert len(rows) == 32
    for model, bench in BENCHMARK.items():
        n = sum(rows[(run, model)][0] for run in range(8))
        total = sum(rows[(run, model)][6] for run in range(8))
        ahead = sum(rows[(run, model)][2] for run in range(8))
        behind = sum(rows[(run, model)][3] for run in range(8))
        low = sum(rows[(run, model)][4] for run in range(8))
        assert n == 500_000
        assert round(total / n, 4) == bench["mean"]
        assert round(100 * ahead / n, 2) == bench["ahead"]
        assert round(100 * behind / n, 2) == bench["behind"]
        assert round(100 * low / n, 2) == bench["low"]
    observed = sum(rows[(run, 1)][1] for run in range(8)) / 500_000
    assert round(observed, 6) == 721.290516


def test_shared_cards_run0_matches_frozen_output_exactly(core_ok):
    recs, _ = core.run_refstream(runs=1)
    mine = rows_from_refstream(recs)
    frozen = {k: v for k, v in frozen_rows().items() if k[0] == 0}
    _assert_rows_equal(mine, frozen)
    assert not recs[:, :, IDX["flags"]].any()  # no session touched a bankroll limit


@pytest.mark.full
def test_shared_cards_all_runs_match_frozen_output_exactly(core_ok):
    recs, _ = core.run_refstream()
    _assert_rows_equal(rows_from_refstream(recs), frozen_rows())
    assert not recs[:, :, IDX["flags"]].any()


def test_independent_randomness_agrees_statistically(core_ok):
    """40,000 sessions on PCG32 streams: each benchmark mean within 4 standard errors."""
    recs, _, _ = core.run_sim(REFERENCE, 40_000, seed=20240229)
    n = len(recs)
    for model, (obs, net) in model_columns(recs).items():
        bal = 100 + net / 10.0
        se = bal.std(ddof=1) / math.sqrt(n)
        bench = BENCHMARK[model]
        assert abs(bal.mean() - bench["mean"]) < 4 * math.hypot(se, bench["se"]), model
        p = (bal > 100).mean()
        se_p = math.sqrt(p * (1 - p) / n)
        assert abs(100 * p - bench["ahead"]) < 4 * 100 * se_p + 0.01, model
    obs = recs[:, IDX["observed"]]
    assert abs(obs.mean() - 721.290516) < 4 * obs.std(ddof=1) / math.sqrt(n) * math.sqrt(1 + n / 500_000)


def test_native_six_to_five_equals_the_derived_adjustment(core_ok):
    """Paying 6:5 inside the engine == subtracting $0.30 per winning natural afterwards."""
    a, _, _ = core.run_sim(REFERENCE, 20_000, seed=5)
    b, _, _ = core.run_sim(replace(REFERENCE, natural_payout_tenths=12), 20_000, seed=5)
    assert np.array_equal(a[:, IDX["net"]] - 3 * a[:, IDX["natural_wins"]], b[:, IDX["net"]])
    assert np.array_equal(a[:, IDX["observed"]], b[:, IDX["observed"]])
    assert not a[:, IDX["flags"]].any() and not b[:, IDX["flags"]].any()


def test_information_only_changes_leave_the_cards_untouched(core_ok):
    """Same seed, different observer: the table's cards (play-every-round result) are identical."""
    base, _, _ = core.run_sim(replace(REFERENCE, max_observed=3000), 3000, seed=11)
    for change in (dict(hole_visibility="when_played"), dict(hole_visibility="never"), dict(miss_ppm=50_000), dict(estimator="naive")):
        other, _, _ = core.run_sim(replace(REFERENCE, max_observed=3000, **change), 3000, seed=11)
        assert np.array_equal(base[:, IDX["reg_net"]], other[:, IDX["reg_net"]]), change


def test_exact_first_round_probabilities():
    """Fresh six-deck shoe: naturals and first-card frequencies against exact values."""
    n = 150_000
    p_nat = 2 * 24 * 96 / (312 * 311)  # P(two-card 21)
    p_both = p_nat * (2 * 23 * 95 / (310 * 309))  # both player and dealer
    shoe = Shoe(session_rng(31337, 0, 0))
    player_nat = dealer_nat = both = first_high = 0
    net = committed = 0
    for _ in range(n):
        shoe.shuffle()
        rr = play_round(shoe, REFERENCE, [8])
        first = shoe.cards[0]
        first_high += first in (1, 10)
        pn = rr.seats[0].natural
        player_nat += pn
        dealer_nat += rr.dealer_natural
        both += pn and rr.dealer_natural
        assert is_natural(shoe.cards[0], shoe.cards[2]) == pn
        net += rr.seats[0].net
        committed += rr.seats[0].committed

    def within(count, p, sigmas=4.0):
        return abs(count / n - p) < sigmas * math.sqrt(p * (1 - p) / n)

    assert within(player_nat, p_nat)
    assert within(dealer_nat, p_nat)
    assert within(both, p_both)
    assert within(first_high, 5 / 13)
    # off the top the frozen tables lose roughly 0.4% of the initial stake; one hand has a
    # standard deviation near 1.15 units, so four standard errors here is about 1.2%
    assert -0.016 < net / 10 / n < 0.008
    assert 1.05 < committed / n < 1.25  # splits and doubles add stakes on top of the initial unit
