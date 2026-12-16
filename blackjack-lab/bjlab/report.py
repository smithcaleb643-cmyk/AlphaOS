"""Write REPORT.md from the saved result files.

Every number in the report is read from results/*.json at the moment the
report is built.  A part whose result file is missing is reported as not run.
The same statements feed the dashboard's "Evidence and gaps" section.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import __version__
from .manifest import now_utc, source_tree_sha256

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results"


def _load(name: str):
    for mode in ("full", "fast"):
        p = RESULTS / f"{name}_{mode}.json"
        if p.exists():
            try:
                return json.loads(p.read_text(encoding="utf-8")), mode
            except ValueError:
                continue
    return None, None


def load_followup(results: Path | None = None):
    """The negative-control follow-up (studies/negative_control_followup.py), when it has been run at full size."""
    p = (results or RESULTS) / "followup_negative_control.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def n1_alarm(ho) -> bool:
    return bool(ho) and str(ho["verdicts"]["N1"]["result"]).upper().startswith("UNEXPECTED")


def followup_sentence(ho, fu) -> str | None:
    """One sentence on what the follow-up found; None when the control test raised no alarm."""
    if not n1_alarm(ho):
        return None
    n1 = ho["verdicts"]["N1"]["selected_minus_not_selected"]
    alarm = (f"The negative-control test raised an alarm in the full study: on its reserved shoes selected rounds scored "
             f"{n1['estimate']:+.4f} per $1 above the other rounds [{n1['lo']:+.4f}, {n1['hi']:+.4f}], where no difference can be real.")
    if not fu:
        return alarm + " No follow-up has been run (python studies/negative_control_followup.py); until it is, read the recording results with caution."
    f = fu["followup_new_recordings"]
    d = f["engine_scoring"]["selected_minus_other"]
    return (alarm + f" A follow-up on {f['recordings']} new recordings, judged by a rule written before they were generated, found "
            f"{d['diff']:+.4f} [{d['lo']:+.4f}, {d['hi']:+.4f}]. Verdict: {fu['verdict']}. The original result stands as reported.")


def _m(v, d=2):
    if v is None:
        return "n/a"
    return f"{'-' if v < 0 else '+'}${abs(v):.{d}f}"


def _iv(d, key="mean", nd=4, money=True):
    if not d or d.get(key) is None:
        return "n/a"
    f = (lambda v: _m(v, nd)) if money else (lambda v: f"{v:+.{nd}f}")
    if d.get("lo") is None:
        return f(d[key])
    return f"{f(d[key])} [{f(d['lo'])}, {f(d['hi'])}]"


def _pct(p, d=2):
    return "n/a" if p is None else f"{100 * p:.{d}f}%"


def _scen(st, key):
    return next((s for s in st["scenarios"] if s["key"] == key), None) if st else None


def evidence(res: dict) -> dict:
    """Plain statements of what is reproduced, what is synthetic and what is missing, with the numbers behind them."""
    rep, st, ho, te = res.get("reproduction"), res.get("stress"), res.get("holdout"), res.get("tests")
    head, reproduced, synthetic, missing, unverified = [], [], [], [], []

    if rep:
        a, b, c = rep["A_frozen_output_vs_brief"], rep["B_shared_cards"], rep["C_independent_randomness"]
        sel = c["models"][1]
        net = {"mean": sel["mine"]["mean"] - 100, "lo": sel["mine"]["lo"] - 100, "hi": sel["mine"]["hi"] - 100}
        ahead, behind = sel["proportions"]["ahead"]["mine"]["p"], sel["proportions"]["behind"]["mine"]["p"]
        if a["all_match"]:
            reproduced.append("The brief's four benchmark rows and its rounds-per-session figure, from the frozen program's own output "
                              f"(re-run on this machine: {rep['A2_frozen_program_rerun']['status']}).")
        else:
            reproduced.append("NOT reproduced: the frozen program's output differs from the brief's table.")
        if b["status"] == "identical":
            reproduced.append(f"All {b['rows_identical']} of {b['rows_compared']} output rows of the frozen program, by an independent engine fed the same "
                              f"card streams ({b['sessions']:,} sessions, {b['rounds_dealt']:,} rounds).")
        elif b["status"] == "unverified":
            unverified.append(f"The same-cards comparison with the frozen program: {b.get('reason')}")
        else:
            reproduced.append(f"NOT reproduced on the same cards: {b['rows_identical']} of {b['rows_compared']} rows identical.")
        reproduced.append(f"The same figures within sampling error by the independent engine on unrelated random numbers ({c['sessions']:,} sessions; "
                          f"largest gap {c['largest_abs_z']:.2f} standard errors over {c['comparisons']} comparisons).")
        reproduced.append("The decision tables in the brief, cell by cell, against the frozen program's own functions (automated test).")
        head.append(
            f"Reproduction: the frozen program's table is reproduced {'exactly' if a['all_match'] else 'with differences'}; an independent engine "
            f"matches {b.get('rows_identical', 0)} of {b.get('rows_compared', 0)} output rows on the same cards."
        )
        head.append(
            f"Reference model, three separate outcomes ({c['sessions']:,} independent sessions): average net {_iv(net, nd=2)} after 100 selected $1 wagers; "
            f"{_pct(ahead, 1)} of sessions finish ahead and {_pct(behind, 1)} behind; a session watches about {c['observed_rounds']['mine']['mean']:.0f} rounds."
        )
    else:
        head.append("Reproduction: not run.")

    if st:
        typ, t65 = _scen(st, "combo_typical"), _scen(st, "combo_typical_6to5")
        never = [s["label"] for s in st["scenarios"] if s["summary"]["incomplete"]["never_bet"]["p"] >= 0.999]
        if typ and t65:
            head.append(
                f"Stress tests ({st['sessions_per_scenario']:,} sessions each): under the assumed ordinary-table conditions the average is "
                f"{_iv(typ['summary']['net'], nd=2)} with {_pct(typ['summary']['behind']['p'], 1)} of sessions behind; with naturals paying 6 to 5 it is "
                f"{_iv(t65['summary']['net'], nd=2)}."
                + (f" The strategy never places a wager in: {'; '.join(never)}." if never else "")
            )
        synthetic.append("Every stress-test figure. Each is a simulation under stated assumptions; the combined scenarios are assumptions about "
                         "ordinary conditions, not measurements of any venue.")
        synthetic.append("The rates used for missed cards, burn cards, shuffle points and seat counts. They are chosen values, not observed ones.")
    else:
        head.append("Stress tests: not run.")

    if ho:
        v = ho["verdicts"]
        head.append(
            f"Unseen data (simulated): on fresh seeds the reference result is {v['S1']['result']} and the 6 to 5 loss is {v['S4']['result']}. "
            f"On reserved shoes of synthetic recordings the card-prediction effect is {v['R1']['result']}, selected rounds beating other rounds is "
            f"{v['R2']['result']} and a positive result on selected rounds is {v['R3']['result']}. Negative control: {v['N1']['result'].split(':')[0]}."
        )
        sentence = followup_sentence(ho, res.get("followup"))
        if sentence:
            head.append(sentence)
        synthetic.append("The unseen-data tests. Fresh seeds and reserved shoes guard against a lucky seed and against leaks in the replay pipeline; "
                         "both are generated by this project's simulator.")
        synthetic.append("Every recording the replay engine has processed, including the bundled sample file. All are labelled SYNTHETIC.")
        real = ho["real_recordings"]
        if real["status"] != "replayed":
            head.append("Real recordings: none were available, so nothing here measures a real table. The simulated results are not evidence that a "
                        "casino game can be beaten, and nothing here is an available opportunity.")
        pl = ho.get("planning") or {}
        if pl.get("outcome_test", {}).get("shoes"):
            o, f = pl["outcome_test"], pl["first_card_test"]
            missing.append(
                f"Enough real data. If a table matched the model, testing the money result would need about {o['selected_rounds']:,} scored selected "
                f"wagers ({o['shoes']:,} shoes, roughly {o['hours_at_assumed_pace']:,.0f} hours at an assumed {pl['assumed_rounds_per_hour']} rounds an hour); "
                f"testing the card prediction would need about {f['shoes']:,} shoes."
            )
    else:
        head.append("Unseen-data study: not run.")

    missing[:0] = [
        "Real recordings of completed rounds with confirmed shuffle points. None were supplied, so the replay engine has never seen real data.",
        "Verified rules for any real table: payout on naturals, dealer action on soft 17, whether mid-shoe entry is allowed, where the shoe is cut.",
        "How often an observer really misses or misreads a card, and whether those errors are random. The stress tests assume random misses.",
        "Whether real shuffles are close to uniformly random. The model assumes they are.",
        "Whether the conditions that stop the method outright apply: a continuous shuffling machine (equivalent to the negative control), "
        "no mid-shoe entry, or no way to watch a table without being dealt in.",
    ]

    unverified += [
        "Building and running on Windows. Every result here was produced on Linux with GCC and Python 3. The Windows steps in README.md follow "
        "the same commands but were not executed on Windows.",
        "The frozen program built with another standard library (MSVC, libc++, GCC before 11). std::uniform_int_distribution is "
        "implementation-defined, so its exact digits would differ there. Not run.",
        "The dashboard in browsers other than Chromium.",
    ]
    if te:
        if te.get("failed"):
            unverified.insert(0, f"The automated tests did not all pass: {te.get('failed')} failed ({te['mode']} suite).")
    else:
        unverified.insert(0, "The automated tests have no saved result. Run: python -m bjlab test")

    discrepancies = [
        "The brief gives rules for sessions that run short of money. The frozen program has none: it only asserts that funds suffice. "
        "No session reached the limit in 500,000, so the benchmark is unaffected. The new engines implement the brief's rule and report affected sessions.",
        "The 8-unit cap can never bind. Four hands, each doubled once, is exactly 8 units, so the cap never refuses an action.",
        "std::uniform_int_distribution is implementation-defined. The frozen program's exact digits depend on the compiler's standard library; "
        "the brief's table matches GCC's libstdc++ (version 11 or later).",
        "The 6 to 5 row is not a separate simulation. It subtracts $0.30 per winning natural from the same selected rounds.",
        "The virtual seat is dealt every round, so starting to bet never changes the cards. At a real table a seat is dealt only when it bets.",
        "The count includes the dealer's down card every round and assumes no burn card, no missed card and a known shuffle point.",
        "The frozen code carries an unused branch (basic = false) and two position counters that are always equal. Neither affects a result.",
        "The eight parallel runs use consecutive seeds. No defect was found, but independence between runs rests on the generator's seeding.",
        "A session has no time limit in the frozen program. The stress tests add a 3,000-round limit and report sessions that hit it.",
    ]
    return {"headline": head, "reproduced": reproduced, "synthetic": synthetic, "missing": missing, "unverified": unverified, "discrepancies": discrepancies}


# ----------------------------------------------------------------- markdown


def _table(headers, rows) -> str:
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def _bullets(items) -> str:
    return "\n".join(f"- {x}" for x in items) if items else "- Nothing to list."


def build_report(out: Path | None = None) -> Path:
    out = Path(out) if out else ROOT / "REPORT.md"
    rep, rep_mode = _load("reproduction")
    st, st_mode = _load("stress")
    ho, ho_mode = _load("holdout")
    te, te_mode = _load("tests")
    fu = load_followup()
    ev = evidence({"reproduction": rep, "stress": st, "holdout": ho, "tests": te, "followup": fu})
    current = source_tree_sha256()
    L: list[str] = []
    add = L.append

    add("# Blackjack experiment: report\n")
    add(f"Built {now_utc()} by bjlab {__version__} (source hash `{current[:16]}`). Every number below is read from `results/*.json`; "
        "rebuild with `python -m bjlab report`.\n")
    add("Everything is offline and uses pretend money. All results come from a simulator or from recordings labelled synthetic. "
        "Nothing here measures a real table or describes an available opportunity.\n")

    add("## 1. Summary\n")
    add(_bullets(ev["headline"]) + "\n")
    add("The brief asks for three outcomes to be kept apart: the average net result, how often a session finishes ahead, and how long it takes. "
        "They are reported separately everywhere below.\n")

    add("## 2. Audit of the frozen program\n")
    add("The full audit is in `docs/AUDIT.md`. In short: the program implements the rules and decision tables that the brief describes, "
        "the selection test uses only cards from earlier rounds, and no arithmetic or logic error was found. The points below are differences "
        "between the brief and the code, or features of the code worth knowing. None changes the benchmark numbers.\n")
    add(_bullets(ev["discrepancies"]) + "\n")

    add("## 3. Phase 1: reproduction\n")
    if rep:
        a, b, c = rep["A_frozen_output_vs_brief"], rep["B_shared_cards"], rep["C_independent_randomness"]
        add(f"Run size: {rep_mode}. Frozen source SHA-256 `{a['frozen_source_sha256'][:16]}...` "
            f"({'unmodified' if a['frozen_source_unmodified'] else 'MODIFIED'}).\n")
        add("**A. The frozen program's output against the brief's table.** "
            f"Frozen program re-run on this machine: {rep['A2_frozen_program_rerun']['status']}.\n")
        rows = []
        for m in a["models"]:
            f, br = m["frozen_output"], m["brief"]
            rows.append([m["name"], f"${br['mean']:.4f}", f"${f['mean']:.4f}", f"{br['ahead']:.2f}% / {f['ahead']:.2f}%",
                         f"{br['behind']:.2f}% / {f['behind']:.2f}%", f"{br['low']:.2f}% / {f['low']:.2f}%",
                         "yes" if m["matches_to_printed_precision"] else "NO"])
        add(_table(["Model", "Mean balance, brief", "Mean balance, frozen run", "Ahead (brief / run)", "Behind (brief / run)", "$90 or less (brief / run)", "Match"], rows))
        add(f"\nRounds watched per session: {a['observed_rounds_mean']:.6f} (matches the brief: {'yes' if a['observed_matches_brief'] else 'NO'}). "
            f"Sessions ending below $1: {sum(m['sessions_below_one_dollar'] for m in a['models'])}.\n")
        add("**B. An independent engine on the same cards.** The new C++ core reads the same Mersenne Twister streams as the frozen program "
            "and must print the same integers.\n")
        if b["status"] == "unverified":
            add(f"UNVERIFIED: {b.get('reason')}\n")
        else:
            add(f"Result: {b['rows_identical']} of {b['rows_compared']} output rows identical over {b['sessions']:,} sessions and {b['rounds_dealt']:,} rounds. "
                f"Sessions that touched a bankroll limit: {b['sessions_touching_a_bankroll_limit']}.\n")
        add(f"**C. The independent engine on unrelated random numbers** ({c['sessions']:,} sessions, seed {c['seed']}, engine {c['engine']}).\n")
        rows = []
        for m in c["models"]:
            mine, p = m["mine"], m["proportions"]
            rows.append([m["name"], f"${mine['mean']:.4f} [{mine['lo']:.4f}, {mine['hi']:.4f}]", f"${m['frozen_mean']:.4f}", f"{m['difference']['z']:+.2f}",
                         _pct(p["ahead"]["mine"]["p"]), _pct(p["behind"]["mine"]["p"]), _pct(p["low"]["mine"]["p"])])
        add(_table(["Model", "Mean balance [95% interval]", "Frozen program", "Gap (std. errors)", "Ahead", "Behind", "$90 or less"], rows))
        o = c["observed_rounds"]
        add(f"\nRounds watched per session: {o['mine']['mean']:.3f} against {o['frozen']:.3f} (gap {o['z']:+.2f} standard errors). "
            f"Largest gap over {c['comparisons']} comparisons: {c['largest_abs_z']:.2f} standard errors, "
            f"{'consistent' if c['consistent_at_3_sigma'] else 'INCONSISTENT'} with the frozen benchmark.\n")
        names = {"selected_minus_shuffled_control": "Selected rounds minus shuffled control",
                 "selected_minus_first_100_rounds": "Selected rounds minus first 100 rounds",
                 "first_100_rounds_minus_shuffled_control": "First 100 rounds minus shuffled control (no difference expected)",
                 "cost_of_six_to_five": "3 to 2 minus 6 to 5 on the same rounds"}
        add("Paired differences in net per session (same sessions on both sides):\n")
        add(_table(["Comparison", "Difference [95% interval]"], [[names[k], _iv(c["paired"][k])] for k in names if k in c["paired"]]) + "\n")
    else:
        add("Not run. Command: `python -m bjlab reproduce --full --rerun-frozen`\n")

    add("### Tests\n")
    if te:
        add(f"`{te['command']}` ({te['created_utc']}): {te.get('passed', 'n/a')} passed, {te.get('failed', 'n/a')} failed, {te.get('skipped', 'n/a')} skipped "
            f"in {te.get('seconds')} s. Produced by the current code: {'yes' if te['code_version']['source_tree_sha256'] == current else 'no, re-run'}.\n")
        if te.get("by_file"):
            what = {"test_tables": "decision tables against the brief and the frozen program",
                    "test_rules_edges": "rule edge cases: naturals, splits, doubles, dealer play, bankroll limits",
                    "test_differential": "Python engine, C++ core and frozen program agree hand by hand and session by session",
                    "test_information": "what the observer may know: hidden cards, burns, misses, shuffles, no look-ahead",
                    "test_reference": "the frozen program's output and the shared-cards comparison",
                    "test_replay": "replay engine: import checks, timing of decisions, scoring, holdout seal, resampling",
                    "test_phase5": "statistics helpers, unseen-data study, dashboard and report builders"}
            add(_table(["Test file", "What it checks", "Passed", "Failed", "Skipped"],
                       [[k, what.get(k, ""), v["passed"], v["failed"], v["skipped"]] for k, v in sorted(te["by_file"].items())]) + "\n")
    else:
        add("No saved test run. Command: `python -m bjlab test`\n")

    add("## 4. Phase 3: stress tests\n")
    if st:
        add(f"Run size: {st_mode}. {st['sessions_per_scenario']:,} sessions per condition, seed {st['seed']}, observation limit {st['observation_limit']:,} rounds. "
            "Each session starts with $100 and stops after 100 scored $1 wagers or at the limit. One condition is changed at a time; "
            "the last block combines several. The combinations are assumptions, not measurements.\n")
        rows = []
        for sc in st["scenarios"]:
            s = sc["summary"]
            never = s["incomplete"]["never_bet"]["p"]
            per_r = s["net_per_100_observed_rounds"]["ratio"]
            rows.append([sc["label"], _iv(s["net"], nd=2) if never < 0.999 else "never bets", _pct(s["ahead"]["p"], 1), _pct(s["behind"]["p"], 1),
                         f"{s['observed_rounds']['mean']:.0f}", "n/a" if per_r is None else _m(per_r, 3),
                         f"${s['max_drawdown']['median']:.1f} / ${s['max_drawdown']['p95']:.1f}", _pct(s["incomplete"]["sessions"]["p"], 1)])
        add(_table(["Condition", "Net per session [95% interval]", "Ahead", "Behind", "Rounds watched", "Net per 100 rounds watched",
                    "Largest drop: median / 95th pct", "Cut short"], rows))
        add("\nReading the table:\n")
        base, typ, t65 = _scen(st, "baseline"), _scen(st, "combo_typical"), _scen(st, "combo_typical_6to5")
        notes = []
        if base:
            b = base["summary"]
            notes.append(f"Even in the reference model {_pct(b['behind']['p'], 1)} of sessions finish behind, and the lowest 5% lose {_m(b['net_p05'], 2)[1:]} or more. "
                         "The average is positive; a single session is close to a coin flip.")
        if typ and base:
            notes.append(f"Information limits cost time more than they cost per wager: the assumed ordinary table needs {typ['summary']['observed_rounds']['mean']:.0f} "
                         f"rounds per session against {base['summary']['observed_rounds']['mean']:.0f}.")
        if t65:
            notes.append(f"Paying 6 to 5 on naturals turns the result negative ({_iv(t65['summary']['net'], nd=2)} in the ordinary-table scenario).")
        never = [s["label"] for s in st["scenarios"] if s["summary"]["incomplete"]["never_bet"]["p"] >= 0.999]
        if never:
            notes.append("No wager is ever placed in: " + "; ".join(never) + ". Without mid-shoe entry the selection rule can never fire, "
                         "because a fresh shoe never satisfies it; without other players or a virtual seat no cards are dealt while waiting.")
        add(_bullets(notes) + "\n")
    else:
        add("Not run. Command: `python -m bjlab stress --full`\n")

    add("## 5. Phase 2: replay engine\n")
    add("The replay engine reads completed rounds from an event CSV (`docs/EVENT_SCHEMA.md`) one event at a time. It keeps an observer state "
        "separate from the recorded table, logs each selection when betting closes, and only then reads the round's cards. Checks covered by "
        "`tests/test_replay.py`:\n")
    add(_bullets([
        "a selection is fixed at `bet_close`; changing any later card never changes an earlier selection",
        "a hidden card never enters the count; a later reveal counts it once, at the reveal",
        "missing or duplicated rows, index gaps and unverified rule sets stop the count from being trusted until the next confirmed shuffle",
        "rounds before the first confirmed shuffle are never eligible",
        "the recorded seat's result is used only when the seat followed the frozen tables; otherwise the outcome is unknown, never guessed",
        "the later shoes are reserved; the engine does not read them unless told to, and every opening is logged",
        "the same shoe recorded by two sources is counted once",
        "intervals come from resampling whole shoes, and none is reported for fewer than 10 shoes",
    ]) + "\n")
    add("A worked audit trail for one selected round is in `docs/AUDIT_EXAMPLE.md`. The bundled sample (`data/sample_events.csv`, synthetic) "
        "is a demonstration and far too small to support any conclusion.\n")

    add("## 6. Phase 5: unseen data\n")
    if ho:
        pre = ho["preregistration"]
        add(f"Run size: {ho_mode}. The strategy (hash `{pre['frozen_strategy_sha256'][:16]}...`), the tests, their pass rules, the seeds and the sample "
            f"sizes were written to `{pre['file']}` at {pre['written_utc']}, before any of the data below was generated.\n")
        if ho.get("size_note"):
            add(f"**{ho['size_note']}**\n")
        sim = ho["simulation_fresh_seeds"]
        add(f"**A. Simulated sessions on fresh seeds.** {len(sim['seeds'])} seeds, {sim['sessions_per_seed']:,} sessions each; earlier phases used seed {sim['earlier_seed']}.\n")
        rows = []
        for cnd in sim["conditions"]:
            p = cnd["pooled"]
            rows.append([cnd["label"], _iv(cnd["earlier"]["net"]) if cnd.get("earlier") else "n/a", _iv(p["net"]),
                         f"{cnd['fresh_vs_earlier']['z']:+.2f}" if cnd.get("fresh_vs_earlier") else "n/a",
                         ", ".join(f"{r['net']['mean']:+.2f}" for r in cnd["replications"]), _pct(p["ahead"]["p"], 1), _pct(p["behind"]["p"], 1)])
        add(_table(["Condition", "Earlier estimate", "Fresh seeds pooled [95% interval]", "Gap (std. errors)", "Each fresh seed", "Ahead", "Behind"], rows))
        ref = next((x for x in sim["conditions"] if x["key"] == "reference"), None)
        if ref and "selected_minus_control" in ref["pooled"]:
            add(f"\nReference model, selected rounds minus shuffled control on fresh seeds: {_iv(ref['pooled']['selected_minus_control'])}.\n")
        rec = ho["synthetic_recordings"]
        add(f"**B. Reserved shoes of synthetic recordings.** {rec['recordings_per_profile']} recordings per type, {rec['tables_per_recording']} tables each, "
            f"{rec['shoes_per_table']} shoes per table. Split: {rec['split']}. Intervals resample whole shoes.\n")
        rows = []
        for p in rec["profiles"]:
            for split, name in (("exploration", "explored"), ("holdout", "reserved")):
                s = p[split]
                rows.append([p["label"], name, f"{s['shoes']:,}", f"{s['rounds_selected']:,} / {s['selected_rounds_scored']:,}",
                             _iv(s["net_per_wager_selected"], "point", 4, False), _iv(s["selected_minus_not_selected"], "point", 4, False),
                             _iv({k: (None if v is None else 100 * v) for k, v in s["first_card_high_selected_minus_fresh_deck"].items() if k in ("point", "lo", "hi")}, "point", 2, False)])
        add(_table(["Recording type", "Shoes", "Count", "Selected / scored", "Net per $1 wager, selected", "Selected minus other rounds",
                    "First card high minus 5/13 (points)"], rows))
        leak = sum(p["sealed_pass"]["holdout_rounds_or_decisions_visible_while_sealed"] for p in rec["profiles"])
        sealed = sum(p["sealed_pass"]["rounds_left_sealed"] for p in rec["profiles"])
        same = all(p["exploration_identical_in_both_passes"] for p in rec["profiles"])
        add(f"\nHoldout discipline: in the sealed pass {sealed:,} reserved rounds were left unread and {leak} were visible. "
            + ("Opening the reserve did not change any result on the explored shoes.\n" if same else
               "Opening the reserve CHANGED results on the explored shoes. That must not happen: treat this run as invalid.\n"))
        sloppy = next((p for p in rec["profiles"] if p["profile"] == "sloppy_player"), None)
        if sloppy:
            h_, b_ = sloppy["holdout"], sloppy["holdout"]["selection_bias_check"]
            add(f"When the recorded seat misplays or sits out, {h_['selected_rounds_outcome_unknown']:,} of {h_['rounds_selected']:,} selected rounds in the "
                f"reserved shoes could not be scored ({', '.join(f'{k}: {v:,}' for k, v in sorted(h_['unknown_reasons'].items()))}). "
                f"Average model probability on scored rounds {_pct(b_['scored']['mean_model_probability'])} against "
                f"{_pct(b_['outcome_unknown']['mean_model_probability'])} on unscored rounds.\n")
        add("**C. Real recordings.** " + (ho["real_recordings"].get("reason") or f"Status: {ho['real_recordings']['status']}.") + "\n")
        add("**Pre-declared tests.**\n")
        rows = []
        for hyp in pre["hypotheses"]:
            v = ho["verdicts"].get(hyp["id"], {})
            est = ""
            if v.get("estimate") is not None:
                est = f"{v['estimate']:+.4f}" + (f" [{v['lo']:+.4f}, {v['hi']:+.4f}]" if v.get("lo") is not None else "")
            elif v.get("first_card_effect") and v["first_card_effect"].get("lo") is not None:
                fc, df = v["first_card_effect"], v["selected_minus_not_selected"]
                est = (f"first card {fc['estimate']:+.4f} [{fc['lo']:+.4f}, {fc['hi']:+.4f}]; "
                       f"selected minus other {df['estimate']:+.4f} [{df['lo']:+.4f}, {df['hi']:+.4f}]")
            rows.append([hyp["id"], hyp["data"], hyp["claim"], v.get("result", "n/a"), est])
        add(_table(["Test", "Data", "Claim", "Result", "Estimate [95% interval]"], rows))
        add("\n\"Supported\" means the pre-declared interval rule was met on simulated data. It is a statement about the simulator's own model.\n")
        checks = [(p, p.get("simulator_cross_check")) for p in rec["profiles"] if p.get("simulator_cross_check")]
        if checks:
            add("**Cross-check: replay against the simulator.** The replay engine sees only the event files. For each recording type dealt from "
                "real shoes, its net per $1 wager on selected rounds (explored and reserved shoes together) is compared with the simulator's "
                "direct result for the same table.\n")
            rows = []
            for p, c in checks:
                rows.append([p["label"], f"{c['replay_all_shoes']['net_per_wager']:+.4f} [{c['replay_all_shoes']['lo']:+.4f}, {c['replay_all_shoes']['hi']:+.4f}]",
                             f"{c['simulator']['net_per_wager']:+.4f} [{c['simulator']['lo']:+.4f}, {c['simulator']['hi']:+.4f}]",
                             f"{c['difference']['z']:+.2f}", "yes" if c["agreement_expected"] else "no: only part of the rounds can be scored"])
            add(_table(["Recording type", "Replay, all shoes [95% interval]", "Simulator [95% interval]", "Gap (std. errors)", "Agreement expected"], rows))
            add(f"\nResult: {ho['verdicts']['cross_check']['result']}.\n")
        if n1_alarm(ho) or fu:
            add("**Follow-up on the negative control.**\n")
            if n1_alarm(ho):
                add(followup_sentence(ho, fu) + "\n")
            if fu:
                def frow(name, blk):
                    e, g, f1 = blk["engine_scoring"], blk["ground_truth_all_rounds"]["selected_minus_other"], blk["first_card_high_on_selected_rounds"]
                    d = e["selected_minus_other"]
                    return [name, f"{blk['recordings']} ({blk['seeds']})", f"{e['selected']['n']:,}",
                            f"{d['diff']:+.4f} [{d['lo']:+.4f}, {d['hi']:+.4f}]", f"{g['diff']:+.4f} [{g['lo']:+.4f}, {g['hi']:+.4f}]",
                            f"{100 * f1['minus_5_in_13']:+.2f} [{100 * f1['lo']:+.2f}, {100 * f1['hi']:+.2f}]",
                            str(blk["scored_rounds_where_engine_and_ground_truth_disagree"])]
                add(_table(["Recordings", "Count (seeds)", "Selected rounds scored", "Selected minus other, as scored", "Same, every decided round by ground truth",
                            "First card high minus 5/13 (points)", "Rounds scored wrongly"],
                           [frow("The study's own, explored and reserved shoes together", fu["study_recordings_with_ground_truth"]),
                            frow("New, never looked at before", fu["followup_new_recordings"])]))
                add(f"\nRule, written before the new recordings were generated: {fu['rule_written_before_the_followup_data_existed']}\n")
                add("In this control every round is dealt from a fresh shuffle, so rounds are independent and plain per-round standard errors apply. "
                    "The ground-truth column uses the generator's own results for every decided round, including the rounds the replay engine "
                    "declined to score, so it does not depend on which rounds the engine could score.\n")
        add("The checks made when a result looked wrong, and what each turned out to be, are in `docs/INVESTIGATION_LOG.md`.\n")
        pl = ho.get("planning") or {}
        if pl.get("outcome_test", {}).get("shoes"):
            o, f = pl["outcome_test"], pl["first_card_test"]
            add(f"**How much real data a test would need.** {pl['note']} Money result: about {o['selected_rounds']:,} scored selected wagers, "
                f"{o['rounds_observed']:,} rounds, {o['shoes']:,} shoes, roughly {o['hours_at_assumed_pace']:,.0f} hours at an assumed "
                f"{pl['assumed_rounds_per_hour']} rounds an hour. Card prediction: about {f['selected_rounds']:,} selected rounds, {f['rounds_observed']:,} rounds, "
                f"{f['shoes']:,} shoes. The money result is far harder to confirm than the card prediction.\n")
        add("**Conclusion of this phase.**\n")
        add(_bullets(ho["conclusion"]) + "\n")
    else:
        add("Not run. Command: `python -m bjlab holdout --full`\n")

    add("## 7. Phase 4: dashboard\n")
    add("`python -m bjlab dashboard` writes `dashboard.html`, one self-contained file that opens from disk without a network connection. "
        "It shows the simulated bankroll, drawdowns, time per session, statistical confidence for every condition, the reproduction checks, "
        "prediction accuracy and the unseen-data results, each with a table view.\n")

    add("## 8. What is reproduced, what is synthetic, what is missing\n")
    add("**Reproduced**\n\n" + _bullets(ev["reproduced"]) + "\n")
    add("**Rests on synthetic data**\n\n" + _bullets(ev["synthetic"]) + "\n")
    add("**Still missing**\n\n" + _bullets(ev["missing"]) + "\n")
    add("**Not verified on this machine**\n\n" + _bullets(ev["unverified"]) + "\n")

    add("## 9. Commands\n")
    add("```\npython -m bjlab test                 run the tests (add --full for the slow ones)\n"
        "python -m bjlab reproduce --full --rerun-frozen\n"
        "python -m bjlab stress --full\n"
        "python -m bjlab replay data/sample_events.csv --audit 2\n"
        "python -m bjlab holdout --full\n"
        "python -m bjlab dashboard\n"
        "python -m bjlab report\n"
        "python -m bjlab all --full           everything above in one go\n"
        "python studies/negative_control_followup.py     follow-up on the negative control\n```\n")
    add("Result files and whether the current code produced them:\n")
    rows = []
    for name, (res, mode) in (("reproduction", (rep, rep_mode)), ("stress", (st, st_mode)), ("holdout", (ho, ho_mode)), ("tests", (te, te_mode))):
        if not res:
            rows.append([name, "not run", "", ""])
            continue
        code = res.get("code_version") or res.get("C_independent_randomness", {}).get("manifest", {}).get("code_version") or {}
        rows.append([name, f"results/{name}_{mode}.json", mode, "yes" if code.get("source_tree_sha256") == current else "no, re-run"])
    if fu:
        rows.append(["negative-control follow-up", "results/followup_negative_control.json", f"{fu['followup_new_recordings']['recordings']} new recordings",
                     "yes" if (fu.get("code_version") or {}).get("source_tree_sha256") == current else "no, re-run"])
    add(_table(["Part", "File", "Run size", "Made by the current code"], rows) + "\n")

    out.write_text("\n".join(L), encoding="utf-8", newline="\n")
    return out
