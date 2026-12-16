# Blackjack experiment: report

Built 2026-12-16T20:36:58Z by bjlab 1.0.0 (source hash `44ea31158ea674d0`). Every number below is read from `results/*.json`; rebuild with `python -m bjlab report`.

Everything is offline and uses pretend money. All results come from a simulator or from recordings labelled synthetic. Nothing here measures a real table or describes an available opportunity.

## 1. Summary

- Reproduction: the frozen program's table is reproduced exactly; an independent engine matches 32 of 32 output rows on the same cards.
- Reference model, three separate outcomes (500,000 independent sessions): average net +$1.33 [+$1.30, +$1.36] after 100 selected $1 wagers; 53.7% of sessions finish ahead and 44.6% behind; a session watches about 721 rounds.
- Stress tests (200,000 sessions each): under the assumed ordinary-table conditions the average is +$1.02 [+$0.97, +$1.07] with 45.8% of sessions behind; with naturals paying 6 to 5 it is -$0.56 [-$0.61, -$0.51]. The strategy never places a wager in: Nobody else plays, no virtual seat; No mid-shoe entry; Ordinary table, no mid-shoe entry.
- Unseen data (simulated): on fresh seeds the reference result is supported and the 6 to 5 loss is supported. On reserved shoes of synthetic recordings the card-prediction effect is supported, selected rounds beating other rounds is supported and a positive result on selected rounds is supported. Negative control: UNEXPECTED.
- The negative-control test raised an alarm in the full study: on its reserved shoes selected rounds scored +0.0125 per $1 above the other rounds [+0.0028, +0.0224], where no difference can be real. A follow-up on 640 new recordings, judged by a rule written before they were generated, found +0.0011 [-0.0023, +0.0045]. Verdict: chance: on four times as much new data the interval includes zero. The original result stands as reported.
- Real recordings: none were available, so nothing here measures a real table. The simulated results are not evidence that a casino game can be beaten, and nothing here is an available opportunity.

The brief asks for three outcomes to be kept apart: the average net result, how often a session finishes ahead, and how long it takes. They are reported separately everywhere below.

## 2. Audit of the frozen program

The full audit is in `docs/AUDIT.md`. In short: the program implements the rules and decision tables that the brief describes, the selection test uses only cards from earlier rounds, and no arithmetic or logic error was found. The points below are differences between the brief and the code, or features of the code worth knowing. None changes the benchmark numbers.

- The brief gives rules for sessions that run short of money. The frozen program has none: it only asserts that funds suffice. No session reached the limit in 500,000, so the benchmark is unaffected. The new engines implement the brief's rule and report affected sessions.
- The 8-unit cap can never bind. Four hands, each doubled once, is exactly 8 units, so the cap never refuses an action.
- std::uniform_int_distribution is implementation-defined. The frozen program's exact digits depend on the compiler's standard library; the brief's table matches GCC's libstdc++ (version 11 or later).
- The 6 to 5 row is not a separate simulation. It subtracts $0.30 per winning natural from the same selected rounds.
- The virtual seat is dealt every round, so starting to bet never changes the cards. At a real table a seat is dealt only when it bets.
- The count includes the dealer's down card every round and assumes no burn card, no missed card and a known shuffle point.
- The frozen code carries an unused branch (basic = false) and two position counters that are always equal. Neither affects a result.
- The eight parallel runs use consecutive seeds. No defect was found, but independence between runs rests on the generator's seeding.
- A session has no time limit in the frozen program. The stress tests add a 3,000-round limit and report sessions that hit it.

## 3. Phase 1: reproduction

Run size: full. Frozen source SHA-256 `462e6647bebb863d...` (unmodified).

**A. The frozen program's output against the brief's table.** Frozen program re-run on this machine: identical.

| Model | Mean balance, brief | Mean balance, frozen run | Ahead (brief / run) | Behind (brief / run) | $90 or less (brief / run) | Match |
|---|---|---|---|---|---|---|
| First 100 rounds of the original shoe sequence | $99.5981 | $99.5981 | 47.56% / 47.56% | 50.72% / 50.72% | 20.88% / 20.88% | yes |
| Selected rounds, 3 to 2 | $101.3335 | $101.3335 | 53.70% / 53.70% | 44.52% / 44.52% | 16.40% / 16.40% | yes |
| Independent shuffled hands at the selected times | $99.6131 | $99.6131 | 47.71% / 47.71% | 50.56% / 50.56% | 20.88% / 20.88% | yes |
| Same selected rounds, payout changed to 6 to 5 | $99.7332 | $99.7332 | 48.54% / 48.54% | 50.71% / 50.71% | 19.42% / 19.42% | yes |

Rounds watched per session: 721.290516 (matches the brief: yes). Sessions ending below $1: 0.

**B. An independent engine on the same cards.** The new C++ core reads the same Mersenne Twister streams as the frozen program and must print the same integers.

Result: 32 of 32 output rows identical over 500,000 sessions and 360,645,258 rounds. Sessions that touched a bankroll limit: 0.

**C. The independent engine on unrelated random numbers** (500,000 sessions, seed 20240229, engine core).

| Model | Mean balance [95% interval] | Frozen program | Gap (std. errors) | Ahead | Behind | $90 or less |
|---|---|---|---|---|---|---|
| First 100 rounds of the original shoe sequence | $99.5876 [99.5557, 99.6196] | $99.5981 | -0.45 | 47.61% | 50.64% | 20.96% |
| Selected rounds, 3 to 2 | $101.3304 [101.2990, 101.3617] | $101.3335 | -0.14 | 53.68% | 44.56% | 16.40% |
| Independent shuffled hands at the selected times | $99.5961 [99.5641, 99.6281] | $99.6131 | -0.73 | 47.63% | 50.63% | 20.98% |
| Same selected rounds, payout changed to 6 to 5 | $99.7293 [99.6985, 99.7602] | $99.7332 | -0.17 | 48.57% | 50.69% | 19.42% |

Rounds watched per session: 721.081 against 721.291 (gap -0.44 standard errors). Largest gap over 17 comparisons: 1.23 standard errors, consistent with the frozen benchmark.

Paired differences in net per session (same sessions on both sides):

| Comparison | Difference [95% interval] |
|---|---|
| Selected rounds minus shuffled control | +$1.7343 [+$1.6895, +$1.7790] |
| Selected rounds minus first 100 rounds | +$1.7427 [+$1.7009, +$1.7845] |
| First 100 rounds minus shuffled control (no difference expected) | -$0.0085 [-$0.0537, +$0.0367] |
| 3 to 2 minus 6 to 5 on the same rounds | +$1.6010 [+$1.5992, +$1.6029] |

### Tests

`python -m bjlab test --full` (2026-12-16T20:36:57Z): 234 passed, 0 failed, 0 skipped in 49.9 s. Produced by the current code: yes.

| Test file | What it checks | Passed | Failed | Skipped |
|---|---|---|---|---|
| test_differential | Python engine, C++ core and frozen program agree hand by hand and session by session | 28 | 0 | 0 |
| test_information | what the observer may know: hidden cards, burns, misses, shuffles, no look-ahead | 28 | 0 | 0 |
| test_phase5 | statistics helpers, unseen-data study, dashboard and report builders | 29 | 0 | 0 |
| test_reference | the frozen program's output and the shared-cards comparison | 8 | 0 | 0 |
| test_replay | replay engine: import checks, timing of decisions, scoring, holdout seal, resampling | 49 | 0 | 0 |
| test_rules_edges | rule edge cases: naturals, splits, doubles, dealer play, bankroll limits | 85 | 0 | 0 |
| test_tables | decision tables against the brief and the frozen program | 7 | 0 | 0 |

## 4. Phase 3: stress tests

Run size: full. 200,000 sessions per condition, seed 20240229, observation limit 3,000 rounds. Each session starts with $100 and stops after 100 scored $1 wagers or at the limit. One condition is changed at a time; the last block combines several. The combinations are assumptions, not measurements.

| Condition | Net per session [95% interval] | Ahead | Behind | Rounds watched | Net per 100 rounds watched | Largest drop: median / 95th pct | Cut short |
|---|---|---|---|---|---|---|---|
| Reference model | +$1.31 [+$1.26, +$1.36] | 53.6% | 44.6% | 721 | +$0.182 | $11.5 / $23.0 | 0.0% |
| Shuffle halfway | +$1.03 [+$0.98, +$1.08] | 52.6% | 45.7% | 1189 | +$0.087 | $11.5 / $23.5 | 0.0% |
| Down card hidden unless turned | +$1.30 [+$1.25, +$1.35] | 53.5% | 44.7% | 734 | +$0.177 | $11.5 / $23.0 | 0.0% |
| Down card never seen | +$1.11 [+$1.06, +$1.16] | 52.9% | 45.4% | 900 | +$0.123 | $11.5 / $23.5 | 0.0% |
| One unknown burn card | +$1.32 [+$1.27, +$1.37] | 53.6% | 44.6% | 724 | +$0.182 | $11.5 / $23.0 | 0.0% |
| Eight unknown burn cards | +$1.26 [+$1.21, +$1.31] | 53.4% | 44.9% | 747 | +$0.169 | $11.5 / $23.0 | 0.0% |
| 5% of cards unread | +$1.26 [+$1.21, +$1.31] | 53.4% | 44.8% | 760 | +$0.165 | $11.5 / $23.0 | 0.0% |
| 20% of cards unread | +$1.10 [+$1.05, +$1.15] | 52.8% | 45.4% | 933 | +$0.117 | $11.5 / $23.5 | 0.0% |
| 20% unread, naive estimate | +$0.98 [+$0.93, +$1.03] | 52.4% | 45.9% | 742 | +$0.133 | $11.5 / $23.5 | 0.0% |
| Dealer stops when all bust | +$1.31 [+$1.26, +$1.36] | 53.6% | 44.6% | 722 | +$0.182 | $11.5 / $23.0 | 0.0% |
| Three seats (virtual seat kept) | +$1.34 [+$1.29, +$1.39] | 53.8% | 44.4% | 704 | +$0.190 | $11.5 / $23.0 | 0.0% |
| Seven seats (virtual seat kept) | +$1.35 [+$1.30, +$1.40] | 53.8% | 44.5% | 708 | +$0.191 | $11.5 / $23.0 | 0.0% |
| Seat dealt only when betting | +$1.37 [+$1.32, +$1.42] | 53.8% | 44.4% | 855 | +$0.161 | $11.5 / $23.0 | 0.0% |
| Nobody else plays, no virtual seat | never bets | 0.0% | 0.0% | 3000 | +$0.000 | $0.0 / $0.0 | 100.0% |
| No mid-shoe entry | never bets | 0.0% | 0.0% | 3000 | +$0.000 | $0.0 / $0.0 | 100.0% |
| Arrive mid-shoe | +$1.33 [+$1.28, +$1.38] | 53.6% | 44.6% | 742 | +$0.179 | $11.5 / $23.0 | 0.0% |
| Naturals pay 6 to 5 | -$0.29 [-$0.34, -$0.24] | 48.4% | 50.8% | 721 | -$0.040 | $11.8 / $23.8 | 0.0% |
| Dealer hits soft 17 | +$1.13 [+$1.08, +$1.18] | 53.0% | 45.3% | 721 | +$0.157 | $11.5 / $23.0 | 0.0% |
| Favourable table | +$1.29 [+$1.24, +$1.34] | 53.4% | 44.8% | 898 | +$0.144 | $11.5 / $23.0 | 0.0% |
| Ordinary table | +$1.02 [+$0.97, +$1.07] | 52.5% | 45.8% | 965 | +$0.106 | $11.5 / $23.5 | 0.0% |
| Half-shoe cut, full table | +$0.79 [+$0.74, +$0.84] | 51.8% | 46.5% | 1335 | +$0.059 | $11.5 / $23.5 | 0.0% |
| Ordinary table, 6 to 5 | -$0.56 [-$0.61, -$0.51] | 47.5% | 51.8% | 965 | -$0.058 | $12.0 / $24.2 | 0.0% |
| Half-shoe cut, full table, 6 to 5 | -$0.76 [-$0.81, -$0.71] | 46.7% | 52.5% | 1335 | -$0.057 | $12.0 / $24.4 | 0.0% |
| Ordinary table, no mid-shoe entry | never bets | 0.0% | 0.0% | 3000 | +$0.000 | $0.0 / $0.0 | 100.0% |

Reading the table:

- Even in the reference model 44.6% of sessions finish behind, and the lowest 5% lose $17.00 or more. The average is positive; a single session is close to a coin flip.
- Information limits cost time more than they cost per wager: the assumed ordinary table needs 965 rounds per session against 721.
- Paying 6 to 5 on naturals turns the result negative (-$0.56 [-$0.61, -$0.51] in the ordinary-table scenario).
- No wager is ever placed in: Nobody else plays, no virtual seat; No mid-shoe entry; Ordinary table, no mid-shoe entry. Without mid-shoe entry the selection rule can never fire, because a fresh shoe never satisfies it; without other players or a virtual seat no cards are dealt while waiting.

## 5. Phase 2: replay engine

The replay engine reads completed rounds from an event CSV (`docs/EVENT_SCHEMA.md`) one event at a time. It keeps an observer state separate from the recorded table, logs each selection when betting closes, and only then reads the round's cards. Checks covered by `tests/test_replay.py`:

- a selection is fixed at `bet_close`; changing any later card never changes an earlier selection
- a hidden card never enters the count; a later reveal counts it once, at the reveal
- missing or duplicated rows, index gaps and unverified rule sets stop the count from being trusted until the next confirmed shuffle
- rounds before the first confirmed shuffle are never eligible
- the recorded seat's result is used only when the seat followed the frozen tables; otherwise the outcome is unknown, never guessed
- the later shoes are reserved; the engine does not read them unless told to, and every opening is logged
- the same shoe recorded by two sources is counted once
- intervals come from resampling whole shoes, and none is reported for fewer than 10 shoes

A worked audit trail for one selected round is in `docs/AUDIT_EXAMPLE.md`. The bundled sample (`data/sample_events.csv`, synthetic) is a demonstration and far too small to support any conclusion.

## 6. Phase 5: unseen data

Run size: full. The strategy (hash `a8082c96c84c4a68...`), the tests, their pass rules, the seeds and the sample sizes were written to `results/holdout_preregistration_full.json` at 2026-12-16T20:02:44Z, before any of the data below was generated.

**A. Simulated sessions on fresh seeds.** 5 seeds, 200,000 sessions each; earlier phases used seed 20240229.

| Condition | Earlier estimate | Fresh seeds pooled [95% interval] | Gap (std. errors) | Each fresh seed | Ahead | Behind |
|---|---|---|---|---|---|---|
| Reference model | +$1.3304 [+$1.2990, +$1.3617] | +$1.3319 [+$1.3097, +$1.3541] | +0.08 | +1.36, +1.35, +1.32, +1.33, +1.30 | 53.7% | 44.6% |
| Ordinary table | +$1.0209 [+$0.9710, +$1.0707] | +$0.9980 [+$0.9758, +$1.0203] | -0.82 | +0.97, +0.96, +0.97, +1.02, +1.06 | 52.5% | 45.7% |
| Ordinary table, 6 to 5 | -$0.5572 [-$0.6062, -$0.5082] | -$0.5837 [-$0.6056, -$0.5619] | -0.97 | -0.61, -0.62, -0.61, -0.56, -0.52 | 47.4% | 51.8% |

Reference model, selected rounds minus shuffled control on fresh seeds: +$1.7411 [+$1.7094, +$1.7728].

**B. Reserved shoes of synthetic recordings.** 160 recordings per type, 5 tables each, 50 shoes per table. Split: within each recording, chronological by whole shoe; the later half is reserved. Intervals resample whole shoes.

| Recording type | Shoes | Count | Selected / scored | Net per $1 wager, selected | Selected minus other rounds | First card high minus 5/13 (points) |
|---|---|---|---|---|---|---|
| Three-seat table, 3 to 2 | explored | 20,000 | 61,070 / 61,070 | +0.0072 [-0.0020, +0.0170] | +0.0128 [+0.0029, +0.0230] | +3.75 [+3.38, +4.12] |
| Three-seat table, 3 to 2 | reserved | 20,000 | 61,929 / 61,929 | +0.0205 [+0.0111, +0.0293] | +0.0284 [+0.0184, +0.0378] | +3.58 [+3.19, +3.97] |
| Three-seat table, 6 to 5 | explored | 20,000 | 63,260 / 63,260 | -0.0101 [-0.0187, -0.0011] | +0.0142 [+0.0048, +0.0240] | +3.59 [+3.19, +3.97] |
| Three-seat table, 6 to 5 | reserved | 20,000 | 62,965 / 62,965 | -0.0016 [-0.0100, +0.0067] | +0.0198 [+0.0104, +0.0291] | +3.50 [+3.12, +3.89] |
| Recorded seat misplays and sits out | explored | 20,000 | 65,467 / 46,821 | +0.0192 [+0.0088, +0.0297] | +0.0104 [-0.0011, +0.0215] | +3.93 [+3.57, +4.29] |
| Recorded seat misplays and sits out | reserved | 20,000 | 65,300 / 46,947 | +0.0287 [+0.0187, +0.0391] | +0.0214 [+0.0096, +0.0329] | +3.52 [+3.14, +3.91] |
| Negative control (count carries no information) | explored | 20,000 | 71,389 / 67,105 | +0.0012 [-0.0075, +0.0095] | +0.0025 [-0.0073, +0.0117] | -0.36 [-0.72, +0.01] |
| Negative control (count carries no information) | reserved | 20,000 | 70,897 / 66,782 | +0.0058 [-0.0032, +0.0147] | +0.0125 [+0.0028, +0.0224] | -0.02 [-0.36, +0.34] |

Holdout discipline: in the sealed pass 1,734,590 reserved rounds were left unread and 0 were visible. Opening the reserve did not change any result on the explored shoes.

When the recorded seat misplays or sits out, 18,353 of 65,300 selected rounds in the reserved shoes could not be scored (divergence: 5,408, seat_did_not_wager: 12,945). Average model probability on scored rounds 42.00% against 41.96% on unscored rounds.

**C. Real recordings.** No real recordings were supplied. Nothing in this project measures a real table.

**Pre-declared tests.**

| Test | Data | Claim | Result | Estimate [95% interval] |
|---|---|---|---|---|
| S1 | simulation, fresh seeds, reference model | Average net after 100 selected $1 wagers is above zero. | supported | +1.3319 [+1.3097, +1.3541] |
| S2 | simulation, fresh seeds, reference model | Selected rounds earn more than the shuffled control (same number of wagers, no selection). | supported | +1.7411 [+1.7094, +1.7728] |
| S3 | simulation, fresh seeds, ordinary-table scenario | Average net stays above zero under the assumed ordinary conditions with 3 to 2 naturals. | supported | +0.9980 [+0.9758, +1.0203] |
| S4 | simulation, fresh seeds, ordinary-table scenario with 6 to 5 naturals | Average net is below zero when naturals pay 6 to 5. | supported | -0.5837 [-0.6056, -0.5619] |
| R1 | synthetic recordings, reserved shoes, three-seat table | On selected rounds the first exposed card is a ten-value card or an ace more often than 5 in 13. | supported | +0.0358 [+0.0319, +0.0397] |
| R2 | synthetic recordings, reserved shoes, three-seat table | Net per $1 wager is higher on selected rounds than on the other rounds. | supported | +0.0284 [+0.0184, +0.0378] |
| R3 | synthetic recordings, reserved shoes, three-seat table | Net per $1 wager on selected rounds is above zero. | supported | +0.0205 [+0.0111, +0.0293] |
| N1 | synthetic recordings, reserved shoes, negative control | Where the count carries no information the pipeline finds no first-card effect and no outcome difference. | UNEXPECTED: an effect appeared where none exists (chance, about 1 time in 10 for two intervals, or a fault) | first card -0.0002 [-0.0036, +0.0034]; selected minus other +0.0125 [+0.0028, +0.0224] |
| REAL | real recordings, reserved shoes | The effects above appear at a real table. | not tested |  |

"Supported" means the pre-declared interval rule was met on simulated data. It is a statement about the simulator's own model.

**Cross-check: replay against the simulator.** The replay engine sees only the event files. For each recording type dealt from real shoes, its net per $1 wager on selected rounds (explored and reserved shoes together) is compared with the simulator's direct result for the same table.

| Recording type | Replay, all shoes [95% interval] | Simulator [95% interval] | Gap (std. errors) | Agreement expected |
|---|---|---|---|---|
| Three-seat table, 3 to 2 | +0.0139 [+0.0073, +0.0205] | +0.0135 [+0.0130, +0.0140] | +0.12 | yes |
| Three-seat table, 6 to 5 | -0.0059 [-0.0119, +0.0002] | -0.0025 [-0.0030, -0.0020] | -1.07 | yes |
| Recorded seat misplays and sits out | +0.0240 [+0.0166, +0.0313] | +0.0135 [+0.0130, +0.0140] | +2.80 | no: only part of the rounds can be scored |

Result: agrees: replay matches the simulator within 3 standard errors.

**Follow-up on the negative control.**

The negative-control test raised an alarm in the full study: on its reserved shoes selected rounds scored +0.0125 per $1 above the other rounds [+0.0028, +0.0224], where no difference can be real. A follow-up on 640 new recordings, judged by a rule written before they were generated, found +0.0011 [-0.0023, +0.0045]. Verdict: chance: on four times as much new data the interval includes zero. The original result stands as reported.

| Recordings | Count (seeds) | Selected rounds scored | Selected minus other, as scored | Same, every decided round by ground truth | First card high minus 5/13 (points) | Rounds scored wrongly |
|---|---|---|---|---|---|---|
| The study's own, explored and reserved shoes together | 160 (883000 .. 883159) | 133,887 | +0.0075 [+0.0007, +0.0142] | +0.0064 [-0.0002, +0.0131] | -0.19 [-0.44, +0.06] | 0 |
| New, never looked at before | 640 (990000 .. 990639) | 533,635 | +0.0011 [-0.0023, +0.0045] | +0.0009 [-0.0024, +0.0042] | +0.01 [-0.11, +0.14] | 0 |

Rule, written before the new recordings were generated: If the 95% interval for selected minus other rounds on the new recordings excludes zero, treat it as a pipeline fault and find it before concluding anything. If it includes zero, attribute the N1 alarm to chance. Either way N1 stays reported exactly as it came out.

In this control every round is dealt from a fresh shuffle, so rounds are independent and plain per-round standard errors apply. The ground-truth column uses the generator's own results for every decided round, including the rounds the replay engine declined to score, so it does not depend on which rounds the engine could score.

The checks made when a result looked wrong, and what each turned out to be, are in `docs/INVESTIGATION_LOG.md`.

**How much real data a test would need.** Planning figures for 80% power at the two-sided 5% level, per data split, if a real table matched the model. Money result: about 56,930 scored selected wagers, 398,884 rounds, 18,514 shoes, roughly 6,648 hours at an assumed 60 rounds an hour. Card prediction: about 1,398 selected rounds, 9,792 rounds, 455 shoes. The money result is far harder to confirm than the card prediction.

**Conclusion of this phase.**

- Unseen simulated sessions (fresh seeds): average net above zero in the reference model is supported; the gain over the shuffled control is supported; the ordinary-table scenario at 3 to 2 is supported; a loss at 6 to 5 is supported.
- Unseen shoes of synthetic recordings: the first-card effect is supported; selected rounds beating the other rounds is supported; net above zero on selected rounds is supported.
- Negative control: UNEXPECTED: an effect appeared where none exists (chance, about 1 time in 10 for two intervals, or a fault).
- Holdout discipline: held (0 reserved rounds were visible while sealed).
- Replay against simulator on the same table: agrees: replay matches the simulator within 3 standard errors.
- Partly scored recordings (Recorded seat misplays and sits out): the scored rounds show +2.40 cents per dollar against +1.35 from the simulator (+2.8 standard errors apart). Rounds that can be scored are not a fair sample of selected rounds, so a result from a partly scored recording must not be read as the strategy's result.
- Real recordings: NOT TESTED. Every number above comes from this project's own simulator, so it shows that the software is consistent with its own model and that its holdout procedure does not leak. It does not show that any real table matches the model, and it is not evidence that a casino game can be beaten.

## 7. Phase 4: dashboard

`python -m bjlab dashboard` writes `dashboard.html`, one self-contained file that opens from disk without a network connection. It shows the simulated bankroll, drawdowns, time per session, statistical confidence for every condition, the reproduction checks, prediction accuracy and the unseen-data results, each with a table view.

## 8. What is reproduced, what is synthetic, what is missing

**Reproduced**

- The brief's four benchmark rows and its rounds-per-session figure, from the frozen program's own output (re-run on this machine: identical).
- All 32 of 32 output rows of the frozen program, by an independent engine fed the same card streams (500,000 sessions, 360,645,258 rounds).
- The same figures within sampling error by the independent engine on unrelated random numbers (500,000 sessions; largest gap 1.23 standard errors over 17 comparisons).
- The decision tables in the brief, cell by cell, against the frozen program's own functions (automated test).

**Rests on synthetic data**

- Every stress-test figure. Each is a simulation under stated assumptions; the combined scenarios are assumptions about ordinary conditions, not measurements of any venue.
- The rates used for missed cards, burn cards, shuffle points and seat counts. They are chosen values, not observed ones.
- The unseen-data tests. Fresh seeds and reserved shoes guard against a lucky seed and against leaks in the replay pipeline; both are generated by this project's simulator.
- Every recording the replay engine has processed, including the bundled sample file. All are labelled SYNTHETIC.

**Still missing**

- Real recordings of completed rounds with confirmed shuffle points. None were supplied, so the replay engine has never seen real data.
- Verified rules for any real table: payout on naturals, dealer action on soft 17, whether mid-shoe entry is allowed, where the shoe is cut.
- How often an observer really misses or misreads a card, and whether those errors are random. The stress tests assume random misses.
- Whether real shuffles are close to uniformly random. The model assumes they are.
- Whether the conditions that stop the method outright apply: a continuous shuffling machine (equivalent to the negative control), no mid-shoe entry, or no way to watch a table without being dealt in.
- Enough real data. If a table matched the model, testing the money result would need about 56,930 scored selected wagers (18,514 shoes, roughly 6,648 hours at an assumed 60 rounds an hour); testing the card prediction would need about 455 shoes.

**Not verified on this machine**

- Building and running on Windows. Every result here was produced on Linux with GCC and Python 3. The Windows steps in README.md follow the same commands but were not executed on Windows.
- The frozen program built with another standard library (MSVC, libc++, GCC before 11). std::uniform_int_distribution is implementation-defined, so its exact digits would differ there. Not run.
- The dashboard in browsers other than Chromium.

## 9. Commands

```
python -m bjlab test                 run the tests (add --full for the slow ones)
python -m bjlab reproduce --full --rerun-frozen
python -m bjlab stress --full
python -m bjlab replay data/sample_events.csv --audit 2
python -m bjlab holdout --full
python -m bjlab dashboard
python -m bjlab report
python -m bjlab all --full           everything above in one go
python studies/negative_control_followup.py     follow-up on the negative control
```

Result files and whether the current code produced them:

| Part | File | Run size | Made by the current code |
|---|---|---|---|
| reproduction | results/reproduction_full.json | full | yes |
| stress | results/stress_full.json | full | yes |
| holdout | results/holdout_full.json | full | yes |
| tests | results/tests_full.json | full | yes |
| negative-control follow-up | results/followup_negative_control.json | 640 new recordings | yes |
