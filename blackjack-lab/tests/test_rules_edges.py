"""Prescribed-card checks of the rules listed in sections 1 and 4.1 of the brief.

Card order in every case: player, dealer up, player, dealer down, then draws
in the order they leave the shoe.  1 is an ace, 10 any ten-value card.

Every reference-rule case is checked three ways: the Python engine, the
compiled core, and the unmodified frozen C++ source.
"""
from dataclasses import replace

import pytest

from bjlab.rules import REFERENCE

from conftest import frozen_rounds

# name, cards, expected (used, net tenths, units committed, natural win, [(total, stake), ...])
REFERENCE_CASES = [
    # --- dealer stands on soft 17; the spare 4 must stay in the shoe
    ("dealer_soft17_stands", [10, 6, 8, 1, 4], (4, 10, 1, False, [(18, 1)])),
    # --- a soft ace is demoted to 1 when 11 would bust
    ("player_soft_ace_demoted", [1, 10, 6, 7, 10], (5, 0, 1, False, [(17, 1)])),
    ("dealer_soft_ace_demoted", [10, 5, 9, 1, 10, 5], (6, -10, 1, False, [(19, 1)])),
    # --- naturals are resolved before any decision
    ("two_naturals_push", [1, 10, 10, 1], (4, 0, 1, False, None)),
    ("player_natural_pays_3_to_2_and_ends_round", [1, 5, 10, 6, 10], (4, 15, 1, True, None)),
    ("dealer_natural_ace_up_beats_20", [10, 1, 10, 10], (4, -10, 1, False, None)),
    ("dealer_natural_ten_up_beats_19", [10, 10, 9, 1], (4, -10, 1, False, None)),
    ("three_card_21_is_even_money", [7, 10, 7, 10, 7], (5, 10, 1, False, [(21, 1)])),
    # --- split aces: one card each, 21 pays even money, no resplit, no hit
    ("split_aces_21_pays_even_money", [1, 6, 1, 10, 10, 10, 10], (7, 20, 2, False, [(21, 1), (21, 1)])),
    ("split_aces_no_resplit", [1, 6, 1, 10, 1, 1, 10], (7, 20, 2, False, [(12, 1), (12, 1)])),
    ("split_aces_one_card_only", [1, 6, 1, 10, 5, 9, 2], (7, 0, 2, False, [(16, 1), (20, 1)])),
    # --- resplit to four hands, then the fifth 8 is played as hard 16
    ("resplit_cap_four_hands", [8, 6, 8, 10, 8, 8, 8, 10, 10, 10, 10], (11, 40, 4, False, [(16, 1), (18, 1), (18, 1), (18, 1)])),
    # --- double after split, first hand finished before the second gets a card
    ("double_after_split_push", [8, 6, 8, 10, 3, 10, 3, 10, 5], (9, 0, 4, False, [(21, 2), (21, 2)])),
    ("double_after_split_win", [8, 6, 8, 10, 3, 10, 3, 10, 10], (9, 40, 4, False, [(21, 2), (21, 2)])),
    ("four_four_vs_five_splits_then_doubles", [4, 5, 4, 10, 7, 10, 6, 10, 10], (9, 40, 4, False, [(21, 2), (20, 2)])),
    # --- multiple split losses: four doubled hands all lose, eight units
    ("max_loss_eight_units", [2, 5, 2, 10, 2, 2, 9, 2, 9, 2, 9, 2, 9, 2, 6], (15, -80, 8, False, [(13, 2)] * 4)),
    # --- pushes
    ("push_18_18", [10, 10, 8, 8], (4, 0, 1, False, [(18, 1)])),
    # --- reference quirk: the dealer still draws after the only player busts
    ("dealer_completes_after_player_bust", [10, 10, 6, 6, 10, 5], (6, -10, 1, False, [(26, 1)])),
    # --- pairs that are never split
    ("tens_never_split", [10, 6, 10, 10, 10], (5, 10, 1, False, [(20, 1)])),
    ("fives_double_instead_of_split", [5, 6, 5, 10, 10, 10], (6, 20, 2, False, [(20, 2)])),
    ("nines_stand_against_seven", [9, 7, 9, 10], (4, 10, 1, False, [(18, 1)])),
    ("nines_split_against_eight", [9, 8, 9, 10, 10, 10], (6, 20, 2, False, [(19, 1), (19, 1)])),
    # --- table boundaries
    ("hard_11_vs_ace_hits", [6, 1, 5, 7, 10], (5, 10, 1, False, [(21, 1)])),
    ("soft_18_vs_nine_hits", [1, 9, 7, 10, 2], (5, 10, 1, False, [(20, 1)])),
    ("soft_18_vs_two_stands", [1, 2, 7, 10, 5], (5, 10, 1, False, [(18, 1)])),
    ("soft_18_vs_three_doubles", [1, 3, 7, 10, 10, 4], (6, 20, 2, False, [(18, 2)])),
    ("hard_12_vs_three_hits", [10, 3, 2, 10, 9, 5], (6, 10, 1, False, [(21, 1)])),
    ("hard_12_vs_four_stands", [10, 4, 2, 10, 10], (5, 10, 1, False, [(12, 1)])),
]


def _check(result: dict, expected, seat: int = 0):
    used, net, committed, natural_win, hands = expected
    s = result["seats"][seat]
    assert result["used"] == used
    assert s["net"] == net
    assert s["committed"] == committed
    assert s["natural_win"] == natural_win
    if hands is not None:
        assert s["hands"] == hands


@pytest.mark.parametrize("name,cards,expected", REFERENCE_CASES, ids=[c[0] for c in REFERENCE_CASES])
def test_reference_rule_cases(engine, name, cards, expected):
    result = engine.round(cards)
    _check(result, expected)
    assert not result["seats"][0]["blocked"]


def test_frozen_source_agrees_on_every_case(oracle_exe):
    results = frozen_rounds(oracle_exe, [c[1] for c in REFERENCE_CASES])
    for (name, _cards, (used, net, committed, natural_win, hands)), got in zip(REFERENCE_CASES, results):
        assert got["used"] == used, name
        assert got["net"] == net, name
        assert got["committed"] == committed, name
        assert got["natural_win"] == natural_win, name
        if hands is not None:
            assert got["hands"] == hands, name


# ------------------------------------------------------------ rule variants


def test_dealer_hits_soft17_variant(engine):
    cfg = replace(REFERENCE, dealer_hits_soft17=True)
    result = engine.round([10, 6, 8, 1, 4], cfg=cfg)
    assert result["used"] == 5 and result["dealer_total"] == 21
    assert result["seats"][0]["net"] == -10


def test_dealer_stops_after_all_bust_variant(engine):
    cfg = replace(REFERENCE, dealer_plays_when_all_bust=False, max_observed=10)
    result = engine.round([10, 10, 6, 6, 10, 5], cfg=cfg)
    assert result["used"] == 5 and not result["dealer_played"]
    assert result["seats"][0]["net"] == -10
    # a live hand still makes the dealer play
    result = engine.round([10, 10, 9, 6, 5], cfg=cfg)
    assert result["used"] == 5 and result["dealer_played"] and result["dealer_total"] == 21


def test_six_to_five_natural(engine):
    cfg = replace(REFERENCE, natural_payout_tenths=12)
    result = engine.round([1, 5, 10, 6], cfg=cfg)
    assert result["seats"][0]["net"] == 12 and result["seats"][0]["natural_win"]
    # a split 21 is still ordinary even money
    result = engine.round([1, 6, 1, 10, 10, 10, 10], cfg=cfg)
    assert result["seats"][0]["net"] == 20


# ---------------------------------------------------------- balance limits


def test_split_refused_when_balance_covers_one_unit(engine):
    result = engine.round([8, 6, 8, 10, 10], caps=(1,))
    s = result["seats"][0]
    assert s["blocked"] and s["hands"] == [(16, 1)] and s["committed"] == 1 and s["net"] == 10


def test_double_refused_falls_through_to_hit(engine):
    result = engine.round([6, 6, 5, 10, 10, 10], caps=(1,))
    s = result["seats"][0]
    assert s["blocked"] and s["hands"] == [(21, 1)] and s["committed"] == 1 and s["net"] == 10


def test_unaffordable_ace_split_plays_soft_twelve_normally(engine):
    result = engine.round([1, 6, 1, 10, 5, 10, 10], caps=(1,))
    s = result["seats"][0]
    assert s["blocked"] and s["hands"] == [(17, 1)] and result["used"] == 7 and s["net"] == 10


def test_two_units_allow_the_split_but_not_the_doubles(engine):
    result = engine.round([8, 6, 8, 10, 3, 10, 3, 10, 10], caps=(2,))
    s = result["seats"][0]
    assert s["blocked"] and s["hands"] == [(21, 1), (21, 1)] and s["committed"] == 2 and s["net"] == 20


def test_three_units_allow_one_double(engine):
    result = engine.round([8, 6, 8, 10, 3, 10, 3, 10, 10], caps=(3,))
    s = result["seats"][0]
    assert s["blocked"] and s["hands"] == [(21, 2), (21, 1)] and s["committed"] == 3 and s["net"] == 30


def test_full_balance_is_never_blocked(engine):
    result = engine.round([2, 5, 2, 10, 2, 2, 9, 2, 9, 2, 9, 2, 9, 2, 6], caps=(8,))
    s = result["seats"][0]
    assert not s["blocked"] and s["committed"] == 8


# ------------------------------------------------------------ several seats


def test_two_seats_one_natural(engine):
    cfg = replace(REFERENCE, other_seats=1, max_observed=10)
    # firsts: 10, A   up: 6   seconds: 10, 10   down: 10   dealer draw: 10
    result = engine.round([10, 1, 6, 10, 10, 10, 10], caps=(8, 8), cfg=cfg)
    assert result["used"] == 7 and result["dealer_played"]
    assert result["seats"][0]["net"] == 10
    assert result["seats"][1]["net"] == 15 and result["seats"][1]["natural_win"]


def test_all_seats_natural_dealer_does_not_play(engine):
    cfg = replace(REFERENCE, other_seats=1, max_observed=10)
    result = engine.round([1, 1, 5, 10, 10, 6, 10], caps=(8, 8), cfg=cfg)
    assert result["used"] == 6 and not result["dealer_played"]
    assert [s["net"] for s in result["seats"]] == [15, 15]


def test_dealer_natural_against_two_seats(engine):
    cfg = replace(REFERENCE, other_seats=1, max_observed=10)
    result = engine.round([10, 1, 1, 10, 10, 10], caps=(8, 8), cfg=cfg)
    assert result["dealer_natural"] and result["used"] == 6
    assert [s["net"] for s in result["seats"]] == [-10, 0]


def test_seats_play_in_order_from_one_shoe(engine):
    cfg = replace(REFERENCE, other_seats=1, max_observed=10)
    # seat0: 10,6 vs 10 hits 5 -> 21; seat1: 9,3 vs 10 hits 9 -> 21; dealer 10+7 stands
    result = engine.round([10, 9, 10, 6, 3, 7, 5, 9], caps=(8, 8), cfg=cfg)
    assert [s["hands"] for s in result["seats"]] == [[(21, 1)], [(21, 1)]]
    assert result["used"] == 8 and result["hole_pos"] == 5


def test_dealer_stops_only_when_every_seat_busts(engine):
    cfg = replace(REFERENCE, other_seats=1, dealer_plays_when_all_bust=False, max_observed=10)
    # both seats bust: 10,6 +10 and 10,5 +10; dealer 10+6 must not draw
    result = engine.round([10, 10, 10, 6, 5, 6, 10, 10, 5], caps=(8, 8), cfg=cfg)
    assert not result["dealer_played"] and result["used"] == 8
    # second seat stands on 20: dealer draws
    result = engine.round([10, 10, 10, 6, 10, 6, 10, 5], caps=(8, 8), cfg=cfg)
    assert result["dealer_played"] and result["used"] == 8 and result["dealer_total"] == 21
    assert [s["net"] for s in result["seats"]] == [-10, -10]
