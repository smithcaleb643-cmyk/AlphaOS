"""The decision tables: brief text == Python == compiled core == frozen C++ source.

The expectations below are a plain-text copy of section 2 of the brief, parsed
here independently of bjlab/rules.py.
"""
from bjlab import core
from bjlab.rules import hilo, selection_test, wants_double, wants_split, wants_stand

from conftest import frozen_tables

BRIEF_SPLIT = """
A,A or 8,8        | all
2,2 or 3,3 or 7,7 | 2-7
4,4               | 5-6
6,6               | 2-6
9,9               | 2-6 and 8-9
5,5 or 10,10      | never
"""

BRIEF_DOUBLE = """
hard 9      | 3-6
hard 10     | 2-9
hard 11     | 2-10
soft 13-14  | 5-6
soft 15-16  | 4-6
soft 17-18  | 3-6
"""

BRIEF_STAND = """
hard 17-21  | all
hard 13-16  | 2-6
hard 12     | 4-6
soft 19-21  | all
soft 18     | 2-8
"""


def _ups(text: str) -> set:
    text = text.strip()
    if text == "all":
        return set(range(1, 11))  # ace (1) through ten-value (10)
    if text == "never":
        return set()
    out = set()
    for part in text.split("and"):
        lo, hi = (int(x) for x in part.strip().split("-"))
        out |= set(range(lo, hi + 1))
    return out


def _span(text: str) -> range:
    if "-" in text:
        lo, hi = (int(x) for x in text.split("-"))
        return range(lo, hi + 1)
    return range(int(text), int(text) + 1)


def expected_split() -> dict:
    out = {}
    for line in BRIEF_SPLIT.strip().splitlines():
        left, right = line.split("|")
        for pair in left.split("or"):
            rank = pair.strip().split(",")[0]
            rank = 1 if rank == "A" else int(rank)
            for up in range(1, 11):
                out[(rank, up)] = up in _ups(right)
    return out


def _expected_total_table(text: str) -> dict:
    out = {}
    for soft in (False, True):
        for total in range(4, 22):
            for up in range(1, 11):
                out[(total, soft, up)] = False
    for line in text.strip().splitlines():
        left, right = line.split("|")
        kind, span = left.split()
        for total in _span(span):
            for up in _ups(right):
                out[(total, kind == "soft", up)] = True
    return out


def test_split_table_python():
    exp = expected_split()
    assert len(exp) == 100
    for (rank, up), want in exp.items():
        assert wants_split(rank, up) == want, (rank, up)


def test_double_and_stand_tables_python():
    for (total, soft, up), want in _expected_total_table(BRIEF_DOUBLE).items():
        assert wants_double(total, soft, up) == want, ("double", total, soft, up)
    for (total, soft, up), want in _expected_total_table(BRIEF_STAND).items():
        if soft and total < 12:
            continue  # not a real holding
        assert wants_stand(total, soft, up) == want, ("stand", total, soft, up)


def test_tables_core_matches_brief(core_ok):
    dumped = core.dump_tables()
    assert dumped["split"] == expected_split()
    exp_d, exp_s = _expected_total_table(BRIEF_DOUBLE), _expected_total_table(BRIEF_STAND)
    for key, got in dumped["double"].items():
        assert got == exp_d[key], ("double", key)
    for key, got in dumped["stand"].items():
        if key[1] and key[0] < 12:
            continue
        assert got == exp_s[key], ("stand", key)
    assert dumped["hilo"] == {r: hilo(r) for r in range(1, 11)}


def test_tables_frozen_source_matches_brief(oracle_exe):
    """The frozen split/dbl/stand functions implement exactly the brief's tables."""
    frozen = frozen_tables(oracle_exe)
    assert frozen["split"] == expected_split()
    exp_d, exp_s = _expected_total_table(BRIEF_DOUBLE), _expected_total_table(BRIEF_STAND)
    assert len(frozen["double"]) == (18 + 10) * 10  # hard 4..21, soft 12..21
    for key, got in frozen["double"].items():
        assert got == exp_d[key], ("double", key)
    for key, got in frozen["stand"].items():
        assert got == exp_s[key], ("stand", key)


def test_spot_checks_from_the_brief():
    assert not wants_split(9, 7) and wants_split(9, 8) and wants_split(9, 9) and not wants_split(9, 10)
    assert wants_split(1, 1) and wants_split(8, 10)  # "all" includes ace and ten
    assert not wants_split(2, 1) and not wants_split(2, 8)
    assert not wants_double(11, False, 1) and wants_double(11, False, 10)
    assert not wants_double(12, True, 5)  # A,A that could not be split
    assert wants_stand(18, True, 8) and not wants_stand(18, True, 9) and not wants_stand(18, True, 1)
    assert not wants_stand(12, False, 3) and wants_stand(12, False, 4)
    assert not wants_stand(16, False, 7) and wants_stand(16, False, 6)


def test_count_values():
    assert [hilo(r) for r in range(1, 11)] == [-1, 1, 1, 1, 1, 1, 0, 0, 0, -1]


def test_selection_boundary_is_exact():
    # four decks left = 208 cards: +7 fails, +8 passes; nothing is rounded
    assert not selection_test(7, 208)
    assert selection_test(8, 208)
    assert not selection_test(8, 209)  # one more card remaining tips it back
    assert selection_test(3, 78) and not selection_test(3, 79)
    assert not selection_test(0, 312)
    assert selection_test(1, 26) and not selection_test(1, 27)
