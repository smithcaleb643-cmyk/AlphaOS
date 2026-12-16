# Event CSV for recorded rounds

The replay engine reads one CSV file of events from completed rounds. One row is one thing an observer could see at one moment. The file is replayed strictly in order, so the order of the rows decides what was known when.

Only use recordings of rounds that are already finished. The tool has no connection to any table, account or live feed, and it stakes pretend money only.

## Columns

The first twelve columns are the header given in the brief. Two were added because the brief's header cannot express them.

| Column | Required | Meaning |
|---|---|---|
| `table_id` | always | Which table. Each `(source_id, table_id)` pair is replayed as its own stream. |
| `shoe_id` | on `shuffle`; recommended everywhere | Label of the shoe. A change of `shoe_id` without a `shuffle` row is treated as a break in the record. |
| `round_id` | every row inside a round | Integer, increasing within a table. A gap means rounds are missing. |
| `event_index` | always | Integer giving the order of events within the table. Rows are sorted by it. Duplicates are rejected. |
| `timestamp` | recommended | ISO 8601, for example `2024-03-01T18:00:12Z`. Used to split shoes chronologically and to report hours observed. Must not run backwards. |
| `event_type` | always | One of the nine types below. |
| `seat` | cards, wagers, actions, settlements | A player seat label, or `dealer`, or `burn`. |
| `hand_id` | player cards, actions, settlements | Distinguishes hands after a split. |
| `visible_rank` | `visible_card`, `reveal` only | `A`, `2` to `10`, `T`, `J`, `Q`, `K`. Must be empty on every other row. |
| `amount` | `wager`, `settlement` | Stake, or net result of one hand (negative for a loss). |
| `rule_set` | recommended | Key into `data/rule_sets.json`. Outcomes under an unlisted or unverified rule set are reported as unknown. |
| `source_id` | recommended | Who or what recorded the row. A source id starting with `SYNTHETIC` labels the whole run as synthetic. |
| `card_id` (added) | every card row | A stable label for one physical card within a shoe. A `reveal` row carries the `card_id` of the `hidden_card` it turns over, so a card is counted once. |
| `action` (added) | `action` rows | `hit`, `stand`, `double` or `split`. |

A file with only the twelve original columns is accepted, but without `card_id` and `action` no recorded result can be confirmed, so outcomes are reported as unknown.

## Event types

| `event_type` | Meaning | Effect on the observer |
|---|---|---|
| `shuffle` | A shuffle was witnessed. | Confirms a shoe boundary; the count restarts at zero. |
| `wager` | A seat placed its opening stake. | None. |
| `bet_close` | Betting closed. | **The selection for this round is decided and written to the decision log here**, before any card of the round is read. |
| `visible_card` | A card dealt face up. | Its rank enters the count. |
| `hidden_card` | A card dealt face down, or a burn card. | Recorded as "left the shoe, rank unknown". Nothing enters the count. |
| `reveal` | A hidden card was turned over. | Its rank enters the count now, once. |
| `action` | A player decision. | None on the count; used to check the seat against the frozen tables. |
| `settlement` | Net result of one hand. | None on the count; used for scoring. |
| `round_end` | The round is complete. | Closes the round. |

## What the engine guarantees

- A decision depends only on rows that came before its `bet_close`. `tests/test_replay.py` truncates the file after each decision and mutates later cards to check this.
- A hidden card never enters the count. If it is never revealed, it never counts. Missing cards are never filled in from later rows.
- Rounds before the first witnessed shuffle are never eligible: the number of cards already gone is unknown.
- The strategy (count values, selection test, decision tables) is hashed and written to `frozen_strategy.json` before the file is opened.
- The later shoes are reserved. They are not read at all unless `--unlock-holdout` is given, and every opening is appended to `holdout_unlock_log.jsonl` in the output folder.

## When the record cannot be trusted

Any of the following stops scoring for the rest of that shoe. Scoring resumes at the next witnessed shuffle. Each case is listed in `exclusions.csv` with its line number and reason.

- a rejected row (unknown event type, missing field, a rank on a hidden card, non-numeric amount)
- a duplicated row or a duplicated `event_index`
- a timestamp earlier than the previous event
- `shoe_id` changing without a `shuffle`
- `round_id` not increasing, or a gap in round numbers (`--gap-policy skip`, the default)
- events for a new round while the previous round is still open
- a card before betting closed, or after settlement began
- a duplicated `card_id`, or a `reveal` for a card that was never dealt hidden
- cards that are impossible for one six-deck shoe (more than 312 cards, more than 24 of a rank, more than 96 ten-value cards): a shuffle was probably not recorded

Decisions already logged are never revised when a problem is found later.

## Scoring a recorded seat

The engine scores the recorded seat named by `--seat` (default `1`). A recorded result stands in for the frozen strategy only when the record supports it:

1. the seat placed a wager in that round;
2. every recorded decision is the one the frozen tables make with the same cards;
3. the dealer's play and every payout agree with a verified rule set.

Otherwise the outcome is `unknown`, with a reason (`seat_did_not_wager`, `divergence`, `rules_unverified`, `payout_mismatch`, `dealer_play_inconsistent`, `round_incomplete` and others). It is never rebuilt from the next recorded cards, because a different decision would have changed which cards came next.

This has a consequence worth knowing. If the seat often departs from the tables, the rounds that can be scored are not a fair sample of the selected rounds, and the result on them is biased. Section 6 of `REPORT.md` measures this on synthetic data.

## Splitting into explored and reserved shoes

Shoes are ordered by the timestamp of their `shuffle` row (by position in the file when there are no timestamps). The earlier shoes are explored; the later share set by `--holdout-fraction` (default one half) is reserved. Whole shoes only: a shoe is never divided. The same shoe recorded by two sources is counted once.

Intervals are computed by resampling whole shoes. None is reported with fewer than 10 shoes.

## Output files

Written to `runs/replay_<file name>/` unless `--out` is given.

| File | Content |
|---|---|
| `summary.json` | every reported number, per split |
| `decision_log.csv` | one row per round, written at `bet_close`: cards seen, running count, remaining estimate, true count, model probability, selected or not, reason |
| `rounds.csv` | the decision row plus what happened: first exposed card, seat status, net result |
| `exclusions.csv` | every loss of trust: line, scope, reason |
| `importer_rejections.csv` | rows rejected on reading |
| `frozen_strategy.json` | the strategy and its SHA-256, written before the data was read |
| `manifest.json` | input file hash, options, code version, environment |
| `audit.txt` | card-by-card trail for the first N selected rounds (`--audit N`) |
| `holdout_unlock_log.jsonl` | one line per opening of the reserved shoes |

## Minimal example

```
table_id,shoe_id,round_id,event_index,timestamp,event_type,seat,hand_id,visible_rank,amount,rule_set,source_id,card_id,action
T1,S1,,1,2024-03-01T18:00:00Z,shuffle,,,,,S17_3TO2_6D,my-notes,,
T1,S1,,2,2024-03-01T18:00:20Z,hidden_card,burn,,,,S17_3TO2_6D,my-notes,S1-c1,
T1,S1,1,3,2024-03-01T18:00:40Z,wager,1,1,,10,S17_3TO2_6D,my-notes,,
T1,S1,1,4,2024-03-01T18:00:45Z,bet_close,,,,,S17_3TO2_6D,my-notes,,
T1,S1,1,5,2024-03-01T18:00:47Z,visible_card,1,1,9,,S17_3TO2_6D,my-notes,S1-c2,
T1,S1,1,6,2024-03-01T18:00:49Z,visible_card,dealer,1,6,,S17_3TO2_6D,my-notes,S1-c3,
T1,S1,1,7,2024-03-01T18:00:51Z,visible_card,1,1,K,,S17_3TO2_6D,my-notes,S1-c4,
T1,S1,1,8,2024-03-01T18:00:53Z,hidden_card,dealer,1,,,S17_3TO2_6D,my-notes,S1-c5,
T1,S1,1,9,2024-03-01T18:00:58Z,action,1,1,,,S17_3TO2_6D,my-notes,,stand
T1,S1,1,10,2024-03-01T18:01:02Z,reveal,dealer,1,10,,S17_3TO2_6D,my-notes,S1-c5,
T1,S1,1,11,2024-03-01T18:01:04Z,visible_card,dealer,1,9,,S17_3TO2_6D,my-notes,S1-c6,
T1,S1,1,12,2024-03-01T18:01:05Z,settlement,1,1,,10,S17_3TO2_6D,my-notes,,
T1,S1,1,13,2024-03-01T18:01:08Z,round_end,,,,,S17_3TO2_6D,my-notes,,
```

The seat holds 19 and stands; the dealer turns a ten under the six, must draw, and busts. Leave out the dealer's draw and the round is still replayed, but its result is reported as unknown (`dealer_play_inconsistent`): the record no longer shows the dealer following the stated rules.

A full synthetic example is in `data/sample_events.csv`. Write another with `python -m bjlab synth --out my_sample.csv`.

## Rule sets

`data/rule_sets.json` lists the rule sets the tool may treat as verified. For a real table, add an entry only when the operator documents the rules for that table and period, and say where in `evidence`. Until then outcomes from that table are reported as unknown; the card-prediction measures, which do not depend on payouts, are still computed.
