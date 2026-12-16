# Investigation log

Every time a result looked wrong during this work, it was written down here: what was seen, what was checked, what it turned out to be, and what changed. Nothing was adjusted to make a number agree with the benchmark or to make a test pass. Where code changed, the reason is given and the earlier result is kept.

All data in this log is simulated. None of it concerns a real table.

## 1. A synthetic recording that never finished

**Seen.** The replay tests were killed by the operating system for using too much memory.

**Cause.** The synthetic generator starts each recording in the middle of a shoe, by dealing until the cut card before it begins to record. In the negative-control profile every round is dealt from a fresh shuffle, so the cut card is never reached and the loop never ended.

**Change.** That profile now records a fixed stretch of rounds before its first shuffle marker. Covered by `tests/test_replay.py::test_every_profile_replays_without_rejections`.

**Effect on results.** None. No result existed yet.

## 2. A false alarm in a quick run of the negative control

**Seen.** The first quick run of Phase 5 (2 recordings, 100 reserved shoes) reported the negative control as "UNEXPECTED": selected rounds beat the other rounds by +0.1768 per $1 [+0.0647, +0.2854].

**Checked.** 60 negative-control recordings (3,000 shoes per half) with the same code: −0.0057 [−0.0230, +0.0115] on explored shoes and +0.0056 [−0.0116, +0.0225] on reserved shoes. The spread of per-recording results matched what chance alone gives (standard deviation of z-scores 0.97).

**Conclusion.** Chance in a very small sample. The pre-declared rule was left as it was.

**Change.** A quick run now states that it is a smoke test and cannot support a conclusion.

## 3. "Holdout discipline: BROKEN" in the first full run

**Seen.** The first full Phase 5 run reported that opening the reserved shoes had changed results on the explored shoes, although it also reported zero reserved rounds visible while sealed. Those two statements contradict each other.

**Cause.** In the negative control, the record claimed shoes of 26 rounds while every round came from a fresh shuffle. Some claimed shoes therefore showed more than 312 cards. The observer's estimate of cards remaining reached zero and the model probability became 0/0, not a number. The check that compares the sealed pass with the opened pass treated "not a number" as different from itself. The two passes were in fact identical.

**Why it mattered beyond the control.** A real recording with a missed shuffle would look the same: more cards than a shoe can hold. The replay engine had no check for it.

**Changes.**

- The observer now notices when the cards seen since the last shuffle cannot come from one six-deck shoe (more than 312 cards, more than 24 of a rank, more than 96 ten-value cards). The replay engine then stops trusting the count for the rest of that shoe. Decisions already logged are never revised. Tests: `test_a_missed_shuffle_is_noticed_when_the_cards_become_impossible`, `test_noticing_an_impossible_shoe_never_rewrites_earlier_decisions`, `test_a_genuine_shoe_never_trips_the_impossible_check`.
- No result file can contain "not a number" any more; such values are written as null.
- The negative control's claimed shoes were shortened from 26 to 21 rounds, about what a real three-seat shoe lasts, so that most claimed shoes are possible.
- The first run is kept unchanged in `results/archive/holdout_full_first_run.json`.

**Effect on results.** Compared with the archived first run, the final run is bit-for-bit identical for the fresh-seed simulations and for the three recording types dealt from genuine shoes (none of which ever trips the new check: 0 exclusions each). Only the negative control changed, as intended: 16,594 claimed shoes were flagged as impossible.

## 4. Reserved shoes looked better than explored shoes

**Seen.** For the three-seat table at 3 to 2, net per $1 wager on selected rounds was +0.0072 [−0.0020, +0.0170] on the explored shoes and +0.0205 [+0.0111, +0.0293] on the reserved shoes, about two standard errors apart. A reserved half that does better than the explored half is not what a leak would produce, but any gap of that size deserves a look.

**Checked.** The simulator's direct answer for the same table (400,000 sessions on each of two seeds) was +0.0135 and +0.0136. Both halves of the recordings straddle it, and all shoes together give +0.0139.

**Conclusion.** Chance. The two halves are two samples of the same quantity.

**Change.** The comparison is now a permanent part of every Phase 5 run ("replay against the simulator"). In the final run the gaps are +0.12 and −1.07 standard errors for the two fully scored recording types.

## 5. A partly scored recording overstates the result

**Seen.** In the same cross-check, the recording type in which the recorded seat sometimes misplays or sits out showed +0.0240 per $1 against +0.0135 from the simulator, 2.8 standard errors apart.

**Cause.** The replay engine scores a round only when the recorded seat played it exactly as the frozen tables require. A misplay can only happen on a hand that needs a decision, so hands that end without one (naturals, for example) are always scored and hands with several decisions are scored less often. The rounds that can be scored are not a fair sample of the selected rounds.

**Conclusion.** This is a property of scoring from a recorded seat, not a fault in the arithmetic. It would apply to real recordings in the same way.

**Change.** None to the engine: guessing the missing outcomes would be worse. The report and dashboard mark this recording type as "agreement not expected", and `docs/EVENT_SCHEMA.md` warns that a result from a partly scored recording must not be read as the strategy's result. The card-prediction measures do not depend on the seat's play and are unaffected.

## 6. The negative control raised an alarm in the final full run

**Seen.** In the final full run the pre-declared test N1 came out "UNEXPECTED". On the reserved shoes of the negative control, selected rounds scored +0.0125 per $1 above the other rounds [+0.0028, +0.0224]. The first-card measure showed nothing (−0.02 points [−0.36, +0.34]). In this control every round is dealt from a fresh shuffle, so no difference can be real. N1 looks at two intervals and so raises a false alarm about 1 time in 10; the other possibility is a fault.

**First suspicion.** The impossible-shoe check added in entry 3 stops a round halfway when it fires. Which round it stops depends on that round's own cards, so the rounds left unscored might not be a fair sample.

**Checked.** `studies/negative_control_followup.py` replays the study's own negative-control recordings again and puts the generator's ground truth beside the engine's scoring:

- Scored rounds where the engine and the ground truth disagree: 0 of 797,888.
- Counting every decided round by ground truth, including the 16,594 rounds the engine left unscored, the difference over all shoes is +0.0064 [−0.0002, +0.0131] against +0.0075 [+0.0007, +0.0142] as scored. The unscored rounds are not what produced the gap.
- Unscored rounds minus scored rounds: −0.0138 [−0.0403, +0.0127] for selected rounds, +0.0179 [−0.0078, +0.0436] for the others. No detectable difference.

So the first suspicion was wrong, and the question stayed open: chance, or a fault not yet found.

**Decisive test.** Before generating any new data, this rule was written down: replay 640 new negative-control recordings on seeds never used before (four times the study). If the 95% interval for selected minus other rounds excludes zero, treat it as a fault and find it. If it includes zero, attribute the alarm to chance. Either way, N1 stays reported as it came out.

**Result.** On the new recordings (533,635 selected and 2,658,191 other scored rounds): +0.0011 [−0.0023, +0.0045]. By ground truth over every decided round: +0.0009 [−0.0024, +0.0042]. First card high on selected rounds minus 5 in 13: +0.01 points [−0.11, +0.14]. Scored rounds where the engine and the ground truth disagree: 0 of 3,191,826. The other rounds average −0.0044 per $1, which is the ordinary cost of playing every round from a fresh shoe.

**Conclusion.** Chance, by the rule fixed in advance. The upper end of the new interval, +0.0045, is about a third of the alarm's estimate.

**What was not done.** N1 was not re-run, re-seeded or redefined. The report and the dashboard show it as "UNEXPECTED", with this follow-up beside it. Results are in `results/followup_negative_control.json`.

**Two things worth stating plainly.**

- The follow-up script has a `--quick` mode that was run once, as a smoke test, on the first 4 of the 640 new seeds before the full follow-up. Its output was far too small to judge anything and the rule was already fixed.
- A limitation remains: the round in which the impossible-shoe check fires is left unscored, and that choice depends on the round's own cards. The follow-up finds no measurable effect of it (the two lines above), and genuine shoes never trigger the check. It is recorded here so that it is not forgotten if real recordings with missed shuffles are ever replayed.

## Summary of what changed and why

| Change | Reason | Could it move a headline number? |
|---|---|---|
| Generator loop for the negative control | it never finished | no |
| "Smoke test" note on quick runs | a quick run raised a false alarm | no |
| Impossible-shoe check in the observer and replay engine | a missed shuffle went unnoticed | only for recordings with impossible shoes; genuine shoes are unaffected (verified identical) |
| "Not a number" written as null | it broke a comparison | no |
| Negative control: 26 to 21 rounds per claimed shoe | claimed shoes were mostly impossible | negative control only |
| Replay-against-simulator cross-check | to explain a gap between halves | no, it adds a check |
| Negative-control follow-up script | N1 raised an alarm | no, it adds a check; N1 is unchanged |

No change was made to the rules of the game, the decision tables, the selection test, the seeds of the pre-declared study or the pass rules of any pre-declared test.
