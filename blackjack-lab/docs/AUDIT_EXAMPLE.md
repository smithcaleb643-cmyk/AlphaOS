# Audit example: one selected round, card by card

This is the actual output of

```
python -m bjlab replay data/sample_events.csv --audit 1
```

on the bundled sample. The sample is SYNTHETIC: it was written by this project's own generator (`python -m bjlab synth`) and shows how the tool works. It is not evidence about any real table.

## What to look for

1. **The decision comes first.** The `BEFORE first card` line and the `test` line are fixed when betting closes. Every card listed under them was dealt afterwards and plays no part in the decision.
2. **The test is the brief's exact integer test.** `52 * running count >= 2 * cards remaining`, with no rounding.
3. **Hidden cards stay out of the count.** At the `hidden` line the running count does not move and only the "unseen" tally goes up. The dealer's down card enters the count at the `reveal` line, once.
4. **One card stays unseen for the whole shoe.** That is the burn card, dealt face down after the shuffle. It is never guessed. With the default `pool` estimator it is treated as still among the unseen cards, so "remaining estimate" is 312 minus the cards actually seen.
5. **The recorded seat's result is used only if the record supports it.** Here seat 1 stood on 19 as the frozen tables require, the dealer's draws follow the stated rules, and the payout matches, so the result is accepted and scaled to a $1 stake.

## The round

```
table T1  shoe T1-S1  round 17  (2024-03-01T18:17:27Z)
  BEFORE first card: running count +14, cards seen 84, unseen but gone 1, remaining estimate 228
  test 52*14 = 728 >= 2*228 = 456  ->  SELECTED (true count +3.19)
  visible  1      hand 1     10                  running count +13, seen 85, unseen 1
  visible  2      hand 1      8                  running count +13, seen 86, unseen 1
  visible  3      hand 1      8                  running count +13, seen 87, unseen 1
  visible  dealer hand 1      5                  running count +14, seen 88, unseen 1
  visible  1      hand 1      9                  running count +14, seen 89, unseen 1
  visible  2      hand 1      3                  running count +15, seen 90, unseen 1
  visible  3      hand 1     10                  running count +14, seen 91, unseen 1
  hidden   dealer (rank not visible)             running count +14, seen 91, unseen 2
  action   1      hand 1     stand               running count +14, seen 91, unseen 2
  action   2      hand 1     double              running count +14, seen 91, unseen 2
  visible  2      hand 1      2                  running count +15, seen 92, unseen 2
  action   3      hand 1     stand               running count +15, seen 92, unseen 2
  reveal   dealer card T1-S1-c93 is 10           running count +14, seen 93, unseen 1
  visible  dealer hand 1      A                  running count +13, seen 94, unseen 1
  visible  dealer hand 1      8                  running count +13, seen 95, unseen 1
  settle   1      hand 1     +5                  running count +13, seen 95, unseen 1
  settle   2      hand 1     +20                 running count +13, seen 95, unseen 1
  settle   3      hand 1     +10                 running count +13, seen 95, unseen 1
  AFTER settlement: running count +13, cards seen 95, unseen but gone 1
  recorded seat 1: supported by the record, net +1.00 per $1 stake
```

Reading it: before the round 84 cards had been seen and the running count was +14. `52 × 14 = 728` is at least `2 × 228 = 456`, so the round was selected. The round's own cards then moved the count from +14 to +13; that change is first used for the next round's decision.

## The run it came from

```
replay of data/sample_events.csv
  sha256 6a55614fe9b42272...   sources: SYNTHETIC-table_3seats-seed7
  NOTE: SYNTHETIC data. This demonstrates the tool; it is not evidence about any real table.
  frozen strategy sha256 a8082c96c84c4a68... (written before the file was read)
  2 table(s), 3704 events, 6 confirmed shoes: 3 exploration / 3 holdout (split by shuffle timestamp)
  rounds decided: 90   unknown boundary or rejected record: 24   sealed holdout rounds: 65
  importer rejections: 0   replay exclusions: 0 

[exploration]  3 shoes, 66 rounds with a confirmed boundary, 1.09 hours observed
  selected rounds: 23  scored: 23  outcome unknown: 0 
  net per $1 wager, selected rounds:      +0.1522   (23 wagers)
  net per $1 wager, not selected:         +0.1395   (43 wagers)
  selected minus not selected:            +0.0126
  pretend bankroll: $100 -> $103.50 over 23 wagers, max drawdown $4.00
  first exposed card ten/ace, selected:   47.83%  (n=23, model says 42.18%)
  first exposed card ten/ace, others:     32.56%  (n=43)   fresh deck 38.46%
  selected minus fresh-deck 5/13:         +9.36 percentage points
  Brier score, model minus constant 5/13: -0.004698   (negative = model predicts better)
  caution: only 3 independent shoes: no interval is reported (at least 10 are required)

[holdout]  SEALED - Reserved shoes were not read. Run again with --unlock-holdout to evaluate them once.
```

Notes on this output:

- 24 rounds came before the first witnessed shuffle on their table and were never eligible, whatever the cards.
- The later three shoes are reserved and were not read (`SEALED`). Opening them takes `--unlock-holdout` and is logged.
- With three shoes no interval is reported. The figures above are an illustration of the output format. They support no conclusion, in either direction.
