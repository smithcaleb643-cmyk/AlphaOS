"""Follow-up on the negative control of the Phase 5 study.

Why this exists
---------------
In the full Phase 5 run the pre-declared test N1 came out "UNEXPECTED": on the
reserved shoes of the negative control, selected rounds scored better than the
other rounds, with a 95% interval that excluded zero.  In that control every
round is dealt from a fresh shuffle, so the count carries no information and no
difference can be real.  The cause is either chance (N1 looks at two intervals,
so it raises a false alarm about 1 time in 10) or a fault in the pipeline.

This script settles which, in two parts:

  study      the study's own negative-control recordings, replayed again with the
             generator's ground truth beside the replay engine's scoring.  It shows
             whether the engine scored any round wrongly and whether the rounds the
             engine could not score (cut short by the impossible-shoe check) differ
             from the ones it scored.
  followup   640 new recordings on seeds nobody has looked at, four times the size
             of the study, judged by the rule below.

The rule was written down before the follow-up data was generated:

    If the 95% interval for "selected minus other rounds" on the new recordings
    excludes zero, treat it as a pipeline fault and find it before concluding
    anything.  If it includes zero, attribute the N1 alarm to chance.  Either
    way N1 stays reported exactly as it came out.

Rounds in this control are independent (a fresh shuffle every round), so plain
per-round standard errors apply and no shoe resampling is needed.

Run:  python studies/negative_control_followup.py            (about 10 minutes on 4 cores)
      python studies/negative_control_followup.py --quick    (a few recordings, to check that it runs)

Everything is simulated and uses pretend money.
"""
from __future__ import annotations

import argparse
import math
import os
import sys
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bjlab.manifest import code_version, environment, now_utc, sha256_file, write_json  # noqa: E402

STUDY_SEED_BASE = 883_000  # Phase 5 negative control: RECORDING_SEED_BASE + 1000 * 3
STUDY_RECORDINGS = 160
FOLLOWUP_SEED_BASE = 990_000  # not used anywhere else
FOLLOWUP_RECORDINGS = 640
TABLES, SHOES = 5, 50
FRESH_DECK_HIGH = 5 / 13
RULE = (
    "If the 95% interval for selected minus other rounds on the new recordings excludes zero, treat it as a pipeline fault and "
    "find it before concluding anything. If it includes zero, attribute the N1 alarm to chance. Either way N1 stays reported "
    "exactly as it came out."
)
CELLS = ("n", "engine", "engine_sq", "truth", "truth_sq", "first_high", "first_seen")


def _recording(seed: int) -> dict:
    """Replay one negative-control recording; totals per (selected, scored) cell, with ground truth alongside."""
    from bjlab.replay.importer import build_streams
    from bjlab.replay.report import load_rule_sets, replay_streams
    from bjlab.replay.schema import COLUMNS
    from bjlab.replay.synth import iter_synthetic_events, rows_as_lines

    rows = list(iter_synthetic_events("negative_control", TABLES, SHOES, seed))
    settled, staked = defaultdict(float), {}
    for r in rows:
        if r["seat"] == "1" and r["event_type"] in ("settlement", "wager"):
            key = (r["table_id"], int(r["round_id"]))
            if r["event_type"] == "settlement":
                settled[key] += float(r["amount"])
            else:
                staked[key] = float(r["amount"])
    imp = build_streams(rows_as_lines(iter(rows)), COLUMNS)
    raw = replay_streams(imp, rule_sets=load_rule_sets(None), unlock_holdout=True)
    out = {}
    mismatches = 0
    for r in raw["rounds"]:
        if r["boundary"] != "confirmed":
            continue
        key = (r["table_id"], r["round_id"])
        truth = settled[key] / staked[key]
        scored = r["seat_status"] == "scored"
        cell = out.setdefault(f"{'selected' if r['selected'] else 'other'}|{'scored' if scored else 'not_scored'}", dict.fromkeys(CELLS, 0.0))
        cell["n"] += 1
        cell["truth"] += truth
        cell["truth_sq"] += truth * truth
        if scored:
            net = r["net_tenths"] / 10.0
            cell["engine"] += net
            cell["engine_sq"] += net * net
            mismatches += abs(net - truth) > 1e-9
        if r["first_exposed_high"] is not None:
            cell["first_seen"] += 1
            cell["first_high"] += bool(r["first_exposed_high"])
    return {"cells": out, "mismatches": mismatches, "exclusions": len(raw["exclusions"]), "rows": imp.rows_read}


def _mean(total: float, total_sq: float, n: float) -> dict:
    if n < 2:
        return {"n": int(n), "mean": None, "se": None}
    mean = total / n
    var = max(0.0, (total_sq - n * mean * mean) / (n - 1))
    return {"n": int(n), "mean": mean, "se": math.sqrt(var / n)}


def _diff(a: dict, b: dict) -> dict:
    if a["mean"] is None or b["mean"] is None:
        return {"diff": None, "se": None, "lo": None, "hi": None, "z": None}
    se = math.hypot(a["se"], b["se"])
    d = a["mean"] - b["mean"]
    return {"diff": d, "se": se, "lo": d - 1.959964 * se, "hi": d + 1.959964 * se, "z": d / se if se else None}


def _block(seed_base: int, recordings: int, workers: int) -> dict:
    t0 = time.time()
    cells = defaultdict(lambda: dict.fromkeys(CELLS, 0.0))
    mismatches = exclusions = rows = 0
    seeds = [seed_base + k for k in range(recordings)]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for res in pool.map(_recording, seeds, chunksize=1):
            for name, cell in res["cells"].items():
                for k in CELLS:
                    cells[name][k] += cell[k]
            mismatches += res["mismatches"]
            exclusions += res["exclusions"]
            rows += res["rows"]

    def scored(group):  # what the replay engine reports
        c = cells[f"{group}|scored"]
        return _mean(c["engine"], c["engine_sq"], c["n"])

    def truth(group, which=("scored", "not_scored")):  # what really happened, from the generator
        n = t = sq = 0.0
        for w in which:
            c = cells[f"{group}|{w}"]
            n, t, sq = n + c["n"], t + c["truth"], sq + c["truth_sq"]
        return _mean(t, sq, n)

    sel_high = sum(cells[f"selected|{w}"]["first_high"] for w in ("scored", "not_scored"))
    sel_seen = sum(cells[f"selected|{w}"]["first_seen"] for w in ("scored", "not_scored"))
    p = sel_high / sel_seen if sel_seen else None
    se_p = math.sqrt(p * (1 - p) / sel_seen) if sel_seen else None
    return {
        "seeds": f"{seeds[0]} .. {seeds[-1]}", "recordings": recordings, "tables_per_recording": TABLES, "claimed_shoes_per_table": SHOES,
        "events": rows, "impossible_shoe_exclusions": exclusions,
        "scored_rounds_where_engine_and_ground_truth_disagree": int(mismatches),
        "engine_scoring": {
            "selected": scored("selected"), "other": scored("other"),
            "selected_minus_other": _diff(scored("selected"), scored("other")),
        },
        "ground_truth_all_rounds": {
            "note": "Every decided round, including those the engine could not score, using the generator's own results.",
            "selected": truth("selected"), "other": truth("other"),
            "selected_minus_other": _diff(truth("selected"), truth("other")),
        },
        "rounds_the_engine_could_not_score": {
            "note": "Rounds cut short when the impossible-shoe check fired. Ground-truth result of those rounds minus the scored rounds.",
            "selected": {"not_scored": truth("selected", ("not_scored",)), "scored": truth("selected", ("scored",)),
                         "difference": _diff(truth("selected", ("not_scored",)), truth("selected", ("scored",)))},
            "other": {"not_scored": truth("other", ("not_scored",)), "scored": truth("other", ("scored",)),
                      "difference": _diff(truth("other", ("not_scored",)), truth("other", ("scored",)))},
        },
        "first_card_high_on_selected_rounds": {
            "n": int(sel_seen), "rate": p, "minus_5_in_13": None if p is None else p - FRESH_DECK_HIGH,
            "lo": None if p is None else p - FRESH_DECK_HIGH - 1.959964 * se_p, "hi": None if p is None else p - FRESH_DECK_HIGH + 1.959964 * se_p,
        },
        "seconds": round(time.time() - t0, 1),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Follow-up on the Phase 5 negative control (simulated, pretend money).")
    ap.add_argument("--quick", action="store_true", help="a few recordings only; the result is written to a separate file")
    ap.add_argument("--workers", type=int, default=max(1, min(8, os.cpu_count() or 2)))
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)
    n_study, n_follow = (2, 4) if args.quick else (STUDY_RECORDINGS, FOLLOWUP_RECORDINGS)
    out = Path(args.out) if args.out else ROOT / "results" / ("followup_negative_control_quick.json" if args.quick else "followup_negative_control.json")

    study = _block(STUDY_SEED_BASE, n_study, args.workers)
    follow = _block(FOLLOWUP_SEED_BASE, n_follow, args.workers)
    d = follow["engine_scoring"]["selected_minus_other"]
    excludes_zero = d["lo"] is not None and (d["lo"] > 0 or d["hi"] < 0)
    result = {
        "created_utc": now_utc(), "quick": bool(args.quick),
        "question": "Was the N1 alarm in the full Phase 5 run chance, or a fault in the pipeline?",
        "rule_written_before_the_followup_data_existed": RULE,
        "study_recordings_with_ground_truth": study,
        "followup_new_recordings": follow,
        "verdict": (
            "FAULT SUSPECTED: the interval on new recordings excludes zero" if excludes_zero else
            "chance: on four times as much new data the interval includes zero"
        ) if not args.quick else "quick run: too small to judge",
        "script_sha256": sha256_file(Path(__file__)),
        "code_version": code_version(), "environment": environment(),
    }
    write_json(out, result)

    def line(name, m):
        return f"    {name:<9} n={m['n']:>9,}  net per $1 {m['mean']:+.4f} (se {m['se']:.4f})" if m["mean"] is not None else f"    {name:<9} n={m['n']}"

    for title, b in (("The study's own recordings, with ground truth", study), ("New recordings", follow)):
        print(f"\n{title}: seeds {b['seeds']}, {b['recordings']} recordings, {b['events']:,} events")
        print(f"  scored rounds where the engine and the ground truth disagree: {b['scored_rounds_where_engine_and_ground_truth_disagree']}")
        e, g = b["engine_scoring"], b["ground_truth_all_rounds"]
        print("  as scored by the replay engine:")
        print(line("selected", e["selected"]))
        print(line("other", e["other"]))
        x = e["selected_minus_other"]
        print(f"    selected minus other {x['diff']:+.4f} [{x['lo']:+.4f}, {x['hi']:+.4f}]  z {x['z']:+.2f}")
        x = g["selected_minus_other"]
        print(f"  every decided round, by ground truth: selected minus other {x['diff']:+.4f} [{x['lo']:+.4f}, {x['hi']:+.4f}]")
        for grp in ("selected", "other"):
            x = b["rounds_the_engine_could_not_score"][grp]
            if x["difference"]["diff"] is not None:
                print(f"  {grp} rounds not scored (n={x['not_scored']['n']:,}) minus scored: {x['difference']['diff']:+.4f} "
                      f"[{x['difference']['lo']:+.4f}, {x['difference']['hi']:+.4f}]")
        f = b["first_card_high_on_selected_rounds"]
        if f["rate"] is not None:
            print(f"  first card high on selected rounds minus 5/13: {100 * f['minus_5_in_13']:+.2f} points [{100 * f['lo']:+.2f}, {100 * f['hi']:+.2f}]")
    print(f"\nRule (written before the new data existed): {RULE}")
    print(f"Verdict: {result['verdict']}")
    print(f"saved {out.relative_to(ROOT) if out.is_relative_to(ROOT) else out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
