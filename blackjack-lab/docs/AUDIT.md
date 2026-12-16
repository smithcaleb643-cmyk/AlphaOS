# Audit of the frozen program

Subject: `reference/equal.cpp`, 108 lines, SHA-256 `462e6647…` (the full hash is checked by `tests/test_reference.py`). The file is the appendix of the brief, copied without changes. Line numbers below refer to that file.

The audit was done before any new engine was written. Its findings were then turned into tests, so each claim here is either checked by a named test or marked as read from the code only.

## Verdict

- The program does what the brief says it does. No arithmetic or logic error was found.
- The selection flag for a round uses only cards from earlier rounds. There is no look-ahead.
- The brief's benchmark table is the program's own output: compiled here with GCC 13.3 on Linux it prints the same counts and totals (see `reference/equal_output_gcc13_linux.txt` and section 3A of `REPORT.md`).
- Nine points are worth knowing before the numbers are used for anything. They are listed under "Findings". None changes the benchmark.

A correct program is evidence about the model it simulates. It is not evidence about any real table.

## What the program does, line by line

### Cards and shuffling (lines 13 to 22)

- Line 16 builds 312 cards as `min(10, 1 + j/24)`: 24 each of ace to nine and 96 ten-value cards. That is six decks.
- `draw()` (lines 17 to 20) is a lazy Fisher–Yates shuffle: the card for position `i` is picked uniformly from positions `i` to 311 at the moment it is dealt. Every order of the shoe is equally likely, and no card exists before it is dealt, so nothing later in the shoe can be read early.
- `reset()` (line 21) undoes the swaps in reverse and returns the array to sorted order. The generator is not reseeded, so successive shoes use successive random numbers.
- The assertion `i == taken` on line 18 always holds. The two counters allow a peek-ahead design that the program never uses.

Checked by: `tests/test_reference.py` (the new C++ core, fed the same Mersenne Twister streams, reproduces the frozen program's output rows exactly: one run in the quick suite, all 32 rows with `--full`) and `tests/test_differential.py` (round-by-round agreement of the Python engine, the C++ core and the unmodified frozen code).

### Decision tables (lines 23 to 40)

`split`, `dbl` and `stand` were compared with section 2 of the brief for every player hand and dealer card. They agree in every cell.

Checked by: `tests/test_tables.py`, which also compiles the frozen functions unchanged (`tests/oracle/frozen_oracle.cpp`) and compares them with the Python tables cell by cell.

### One round (lines 41 to 69)

- Deal order (line 58): player, dealer up card, player, dealer down card.
- Naturals (line 61): if either side has 21 in two cards the round ends at once. Player natural alone pays 1.5, both push, dealer natural alone loses 1. The dealer therefore checks the down card under a ten as well as under an ace, and the player never loses more than one unit to a dealer natural. There is no insurance.
- Splits (lines 46 to 49): any two cards of equal value, up to four hands, aces never resplit. Hands are played depth-first: the first split hand is finished, including its own resplits, before the second receives its second card.
- Split aces receive one card each (line 51). A ten on a split ace counts as 21 and pays even money, because naturals are only tested before play.
- Doubling (line 52): on the first two cards of any hand, including after a split, one card only.
- Dealer (line 63): draws to 17 and stands on soft 17. The dealer draws even when every player hand has already bust.
- Settlement (line 65) and the cost check (line 66) are consistent: cost is `1 + splits + doubles`, and the absolute result never exceeds the cost.

Checked by: `tests/test_rules_edges.py` (hand-built shoes for each rule above), `tests/test_differential.py`.

### The experiment (lines 78 to 108)

- 8 runs of 62,500 sessions: 500,000 sessions.
- Each session starts on a fresh shoe with a running count of zero (lines 84 to 85).
- The shoe is reshuffled when 234 or more cards have been used, checked before a round begins (line 89). A round that starts at 233 is played to the end.
- **Selection** (lines 90 to 91): `flagged = rc*52 >= 2*(312 - pos)` is computed from `rc` and `pos` before `Game g` deals a card.
- **Count update** (lines 100 to 102): after the round, every card dealt in it is added to `rc`: +1 for two to six, −1 for ace and ten-value cards. This includes the dealer's down card in every round.
- A virtual seat plays every round with basic strategy (line 92), whether or not the round is selected. Starting to bet therefore never changes which cards are dealt.
- A session ends after exactly 100 selected rounds (line 88). There is no time limit.
- Four results are kept per session (line 104):

| Model | What it is |
|---|---|
| 0 | the first 100 rounds of the same shoe sequence, every round played |
| 1 | the 100 selected rounds, naturals paid 3 to 2 |
| 2 | 100 rounds each dealt from a freshly shuffled shoe (`fresh`, line 96), one per selected round |
| 3 | model 1 with $0.30 taken off for every winning natural, rounded to ten cents |

- Output (line 107): per run and model, the number of sessions, rounds watched, sessions ahead, behind, at $90 or less, below $1, and the sum and sum of squares of the final balance.

## The look-ahead question

The brief's concern is whether selection could be using information from the round being selected. It is not:

1. `flagged` is assigned on line 91, before line 92 creates the `Game` and deals.
2. `rc` is only changed on line 101, after the round, and on line 89 at a shuffle.
3. `pos` is the number of cards used before the round.
4. Cards are generated at the moment they are dealt (line 18), so no later card exists when the flag is computed.

The new engines keep this separation by construction. In `bjlab/observer.py` the observer has no reference to the shoe at all, and `tests/test_information.py` checks that changing any card of a later round leaves every earlier selection unchanged.

## Findings

1. **Bankroll rules are assertions, not rules.** The brief describes what happens when a session cannot cover a wager. The program only asserts that it can (lines 93 and 97). Compiled with assertions on, no assertion fires in 500,000 sessions and no session ends below $1, so the benchmark is unaffected. The new engines implement the brief's rules and report how many sessions touch them (none in the reference run).

2. **The 8-unit cap never binds.** `h + nd < budget` with at most four hands allows a fourth double at `4 + 3 = 7`. Four hands doubled once each is exactly eight units, the maximum the rules can reach anyway.

3. **The exact digits depend on the C++ standard library.** `std::uniform_int_distribution` is implementation-defined. The brief's table matches GCC's libstdc++ from version 11. Built with MSVC or libc++ the program should give statistically equal results with different digits. That has not been run here and is labelled unverified. For the same reason the new engines use their own generator (PCG32 with an unbiased bounded draw), which gives identical streams in Python and C++ on any platform.

4. **The 6 to 5 row is derived, not simulated.** Model 3 subtracts $0.30 per winning natural from model 1's rounds. For a flat $1 wager that is exact, and the independent engine, which pays 6 to 5 at settlement, agrees with it. It does mean models 1 and 3 share every card.

5. **The control is "top of a fresh shoe".** Model 2 deals each control round from the first cards of a newly shuffled shoe. That is the right control for the question asked (same number of wagers, no information). It is not the same as "the rounds that were not selected".

6. **The virtual seat is a strong assumption.** The watcher is dealt cards in every round without staking anything. At a real table a seat receives cards only when it bets, and mid-shoe entry may be forbidden. Phase 3 tests both. Without mid-shoe entry the rule never fires, because a fresh shoe can never satisfy it.

7. **The count sees everything.** Every card, including the dealer's down card in every round, enters the count; there is no burn card, no misread card and the shuffle point is known exactly. Phase 3 relaxes each.

8. **Dead code and redundant state.** The `basic = false` branch (dealer-style play) is never called. `i` and `taken` are always equal. Neither affects a result.

9. **Seeds are consecutive integers.** Runs use `288409 + run` and `229842 + run`. Nothing wrong was found: the independent engine on unrelated random numbers agrees within sampling error (largest gap 1.23 standard errors over 17 comparisons). Independence between runs still rests on the generator's seeding routine.

Two smaller notes:

- A session has no time limit and the average session watches about 721 rounds to place 100 wagers. The average net result, the share of sessions ahead, and the time needed are three different outcomes and are reported separately throughout.
- Balances are multiples of $0.50 and are exact in floating point. Only model 3 needs the rounding on line 104.

## What the audit cannot tell you

- Whether any real table deals, shuffles and pays as the model assumes.
- Whether an observer can read every card.
- Whether the result survives real recordings. None were available; see section 8 of `REPORT.md`.
