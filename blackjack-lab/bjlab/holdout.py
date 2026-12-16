"""Phase 5: does the apparent advantage survive data it has not seen?

Three kinds of unseen data are possible.  This module is explicit about which
ones were actually available.

  A. Unseen simulated sessions.  The reference model and two combined scenarios
     are run again on master seeds that no earlier phase used.  This tests
     whether the Phase 1 and Phase 3 results were accidents of one seed.

  B. Unseen shoes of synthetic recordings.  Large labelled synthetic recordings
     go through the real replay pipeline.  The later half of every recording's
     shoes is sealed, the earlier half is analysed, then the sealed half is
     opened once.  This tests the pipeline and the holdout discipline.  One
     recording type is a negative control in which the count carries no
     information at all; a sound pipeline must find nothing there.

  C. Unseen shoes of real recordings.  None ship with this project.  If the
     caller supplies event files they are replayed here; otherwise this part is
     reported as not tested.

A and B are produced by this project's own simulator.  They cannot show that a
real table behaves like the model.  Only C can, and C needs real recordings.

The strategy is frozen, and the hypotheses, pass rules, seeds and sample sizes
are written to disk, before any of the new data is generated.
"""
from __future__ import annotations

import math
import os
import time
from collections import Counter
from dataclasses import replace
from pathlib import Path

import numpy as np

from .manifest import code_version, environment, now_utc, write_json
from .rules import REFERENCE, strategy_fingerprint
from .stats import _norm_ppf, mean_ci, required_n_for_mean, two_sample_z, wilson

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results"

EARLIER_SEED = 20240229  # used by Phases 1 and 3
FRESH_SEEDS = (731_000_001, 731_000_002, 731_000_003, 731_000_004, 731_000_005)
RECORDING_SEED_BASE = 880_000  # recording k of a profile uses seed RECORDING_SEED_BASE + k
CROSS_CHECK_SEED = 731_000_101  # simulator runs that the replayed recordings are compared with
BRIEF_SELECTED_NET = 1.3335  # $101.3335 - $100, the brief's table
ASSUMED_ROUNDS_PER_HOUR = 60  # stated assumption, used only to translate rounds into hours

RECORDING_PROFILES = (
    ("table_3seats", "Three-seat table, 3 to 2",
     "Finite six-deck shoe, three seats, one unseen burn card, down card seen only when turned."),
    ("six_to_five", "Three-seat table, 6 to 5",
     "The same table with naturals paying 6 to 5."),
    ("sloppy_player", "Recorded seat misplays and sits out",
     "The recorded seat departs from the frozen tables on some decisions and sits out some rounds, "
     "so part of the selected rounds cannot be scored."),
    ("negative_control", "Negative control (count carries no information)",
     "Every round is dealt from a freshly shuffled shoe while the record claims ordinary shoes. "
     "This is also how a continuous shuffling machine behaves."),
)

HYPOTHESES = [
    {"id": "S1", "data": "simulation, fresh seeds, reference model",
     "claim": "Average net after 100 selected $1 wagers is above zero.",
     "pass_rule": "Supported if the pooled 95% interval lies above zero; contradicted if it lies below zero; otherwise inconclusive."},
    {"id": "S2", "data": "simulation, fresh seeds, reference model",
     "claim": "Selected rounds earn more than the shuffled control (same number of wagers, no selection).",
     "pass_rule": "Supported if the pooled paired 95% interval lies above zero."},
    {"id": "S3", "data": "simulation, fresh seeds, ordinary-table scenario",
     "claim": "Average net stays above zero under the assumed ordinary conditions with 3 to 2 naturals.",
     "pass_rule": "Supported if the pooled 95% interval lies above zero."},
    {"id": "S4", "data": "simulation, fresh seeds, ordinary-table scenario with 6 to 5 naturals",
     "claim": "Average net is below zero when naturals pay 6 to 5.",
     "pass_rule": "Supported if the pooled 95% interval lies below zero."},
    {"id": "R1", "data": "synthetic recordings, reserved shoes, three-seat table",
     "claim": "On selected rounds the first exposed card is a ten-value card or an ace more often than 5 in 13.",
     "pass_rule": "Supported if the whole-shoe bootstrap 95% interval of (selected frequency - 5/13) lies above zero."},
    {"id": "R2", "data": "synthetic recordings, reserved shoes, three-seat table",
     "claim": "Net per $1 wager is higher on selected rounds than on the other rounds.",
     "pass_rule": "Supported if the whole-shoe bootstrap 95% interval of the difference lies above zero."},
    {"id": "R3", "data": "synthetic recordings, reserved shoes, three-seat table",
     "claim": "Net per $1 wager on selected rounds is above zero.",
     "pass_rule": "Supported if the whole-shoe bootstrap 95% interval lies above zero."},
    {"id": "N1", "data": "synthetic recordings, reserved shoes, negative control",
     "claim": "Where the count carries no information the pipeline finds no first-card effect and no outcome difference.",
     "pass_rule": "As required if both 95% intervals (first-card effect, selected minus not selected) include zero. "
                  "Each interval excludes zero by chance about 5% of the time."},
    {"id": "REAL", "data": "real recordings, reserved shoes",
     "claim": "The effects above appear at a real table.",
     "pass_rule": "Can only be evaluated on real recordings replayed with the reserved shoes opened once."},
]


def _verdict(lo, hi, direction: int = 1) -> str:
    """direction +1: the claim is 'above zero'; -1: 'below zero'."""
    if lo is None or hi is None:
        return "no interval (too little data)"
    if direction > 0:
        return "supported" if lo > 0 else ("contradicted" if hi < 0 else "inconclusive")
    return "supported" if hi < 0 else ("contradicted" if lo > 0 else "inconclusive")


def _load_json(path: Path):
    import json

    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def earlier_estimates() -> dict:
    """What Phases 1 and 3 reported (preferring the full-size runs)."""
    out = {}
    for mode in ("full", "fast"):
        rep = _load_json(RESULTS / f"reproduction_{mode}.json")
        if rep and "reference" not in out:
            c = rep["C_independent_randomness"]
            m = c["models"][1]["mine"]
            d = c["paired"]["selected_minus_shuffled_control"]
            out["reference"] = {
                "source": f"results/reproduction_{mode}.json", "sessions": c["sessions"], "seed": c["seed"],
                "net": {"mean": m["mean"] - 100.0, "se": m["se"], "lo": m["lo"] - 100.0, "hi": m["hi"] - 100.0},
                "selected_minus_control": {k: d[k] for k in ("mean", "se", "lo", "hi")},
            }
        st = _load_json(RESULTS / f"stress_{mode}.json")
        if st:
            for key, name in (("combo_typical", "ordinary"), ("combo_typical_6to5", "ordinary_6to5")):
                if name in out:
                    continue
                sc = next((s for s in st["scenarios"] if s["key"] == key), None)
                if sc:
                    n = sc["summary"]["net"]
                    out[name] = {
                        "source": f"results/stress_{mode}.json", "sessions": st["sessions_per_scenario"], "seed": st["seed"],
                        "net": {k: n[k] for k in ("mean", "se", "lo", "hi")},
                    }
    return out


# --------------------------------------------------------------- part A


def _simulation_conditions():
    from .stress import SCENARIOS

    by_key = {s[0]: s for s in SCENARIOS}
    return [
        ("reference", "Reference model", "Exactly the Phase 1 model.", REFERENCE),
        ("ordinary", by_key["combo_typical"][2], by_key["combo_typical"][3], by_key["combo_typical"][4]),
        ("ordinary_6to5", by_key["combo_typical_6to5"][2], by_key["combo_typical_6to5"][3], by_key["combo_typical_6to5"][4]),
    ]


def run_fresh_seed_simulations(sessions: int, engine: str, earlier: dict) -> dict:
    from .runner import run_condition
    from .sim import IDX

    out = {"sessions_per_seed": sessions, "seeds": list(FRESH_SEEDS), "earlier_seed": EARLIER_SEED, "conditions": []}
    for key, label, description, cfg in _simulation_conditions():
        nets, diffs, reps = [], [], []
        scored_total = observed_total = 0
        for seed in FRESH_SEEDS:
            run = run_condition(f"holdout_{key}_{seed}", cfg, sessions, seed, engine=engine, n_paths=0, save=False)
            recs = run["recs"].astype(np.int64)
            net = recs[:, IDX["net"]] / 10.0
            nets.append(net)
            scored_total += int(recs[:, IDX["scored"]].sum())
            observed_total += int(recs[:, IDX["observed"]].sum())
            rep = {"seed": seed, "net": mean_ci(net), "ahead": wilson(int((net > 0).sum()), len(net)),
                   "behind": wilson(int((net < 0).sum()), len(net)),
                   "records_sha256": run["manifest"]["data"]["records_sha256"], "engine": run["manifest"]["engine"]}
            if cfg.phantom_seat:
                d = net - recs[:, IDX["ctl_net"]] / 10.0
                diffs.append(d)
                rep["selected_minus_control"] = mean_ci(d)
            reps.append(rep)
        pooled_net = np.concatenate(nets)
        entry = {
            "key": key, "label": label, "description": description, "config": cfg.to_dict(),
            "replications": reps,
            "pooled": {
                "sessions": int(pooled_net.size), "net": mean_ci(pooled_net),
                "ahead": wilson(int((pooled_net > 0).sum()), pooled_net.size),
                "tied": wilson(int((pooled_net == 0).sum()), pooled_net.size),
                "behind": wilson(int((pooled_net < 0).sum()), pooled_net.size),
                "mean_rounds_observed": observed_total / pooled_net.size,
                "mean_wagers_scored": scored_total / pooled_net.size,
                "net_sd_per_session": float(pooled_net.std(ddof=1)),
            },
            "earlier": earlier.get(key),
        }
        if diffs:
            entry["pooled"]["selected_minus_control"] = mean_ci(np.concatenate(diffs))
        if entry["earlier"]:
            e, p = entry["earlier"]["net"], entry["pooled"]["net"]
            entry["fresh_vs_earlier"] = two_sample_z(p["mean"], p["se"], e["mean"], e["se"])
            covered = sum(1 for r in reps if r["net"]["lo"] <= e["mean"] <= r["net"]["hi"])
            entry["replications_whose_interval_covers_earlier_estimate"] = covered
        out["conditions"].append(entry)
    return out


# --------------------------------------------------------------- part B


def _recording_job(job):
    """One synthetic recording: generate, import, replay sealed, then replay opened.  Runs in a worker process."""
    profile, seed, tables, shoes = job
    from .replay.importer import build_streams
    from .replay.report import load_rule_sets, replay_streams, shoe_matrix
    from .replay.schema import COLUMNS
    from .replay.synth import iter_synthetic_events, rows_as_lines

    imp = build_streams(rows_as_lines(iter_synthetic_events(profile, tables, shoes, seed)), COLUMNS)
    rule_sets = load_rule_sets(None)

    def split_stats(raw, split):
        matrix, cal, reasons = shoe_matrix(raw, split)
        rounds = [r for r in raw["rounds"] if r["split"] == split and r["boundary"] == "confirmed"]
        selected = [r for r in rounds if r["selected"]]
        bias = {}
        for name, rs in (("scored", [r for r in selected if r["seat_status"] == "scored"]),
                         ("unknown", [r for r in selected if r["seat_status"] != "scored"])):
            ps = [r["p_high_model"] for r in rs if r["p_high_model"] is not None]
            highs = [r["first_exposed_high"] for r in rs if r["first_exposed_high"] is not None]
            bias[name] = [len(rs), float(sum(ps)), len(ps), int(sum(1 for h in highs if h)), len(highs)]
        return {"matrix": matrix, "cal": cal, "reasons": dict(reasons), "rounds": len(rounds), "selected": len(selected), "bias": bias}

    # pass 1: the reserved shoes stay sealed
    sealed = replay_streams(imp, rule_sets=rule_sets, unlock_holdout=False)
    first = split_stats(sealed, "exploration")
    leaked = sum(1 for r in sealed["rounds"] if r["split"] == "holdout") + sum(1 for d in sealed["decisions"] if d["split"] == "holdout")
    plan = sealed["plan"]
    info = {
        "seed": seed, "rows": imp.rows_read, "importer_rejections": len(imp.rejections), "exclusions": len(sealed["exclusions"]),
        "shoes_total": plan["shoes_total"], "shoes_exploration": plan["shoes_exploration"], "shoes_holdout": plan["shoes_holdout"],
        "sealed_shoes": sealed["sealed_shoes"], "sealed_rounds": sealed["sealed_rounds"],
        "holdout_rounds_or_decisions_visible_while_sealed": leaked,
        "unknown_boundary_rounds": sum(1 for d in sealed["decisions"] if d["boundary"] != "confirmed"),
    }
    del sealed
    # pass 2: opened once
    opened = replay_streams(imp, rule_sets=rule_sets, unlock_holdout=True)
    again = split_stats(opened, "exploration")
    info["exploration_identical_in_both_passes"] = bool(
        np.array_equal(first["matrix"], again["matrix"], equal_nan=True) and first["rounds"] == again["rounds"] and first["selected"] == again["selected"]
    )
    info["exclusions"] += sum(1 for e in opened["exclusions"]) - info["exclusions"]
    return {"info": info, "exploration": first, "holdout": split_stats(opened, "holdout")}


def _profile_config(profile: str):
    """The simulator settings that describe the same table as a recording type (None when there is none)."""
    from .replay.synth import PROFILES

    prof = PROFILES[profile]
    if prof["fresh_each_round"]:
        return None
    return replace(
        REFERENCE, cut=prof["cut"], other_seats=prof["seats"] - 1, burn_cards=prof["burn"], natural_payout_tenths=prof["payout"],
        hole_visibility="when_played", dealer_plays_when_all_bust=False, max_observed=3000,
    )


def simulator_cross_check(entry: dict, sessions: int, engine: str) -> dict | None:
    """Compare what the replay measured from the event files with the simulator's direct answer for the same table.

    The replay engine sees only the recorded events.  If its counting, selection
    and scoring are right, its net per wager on selected rounds must agree with
    the simulator within sampling error.  Where the recorded seat does not always
    follow the frozen tables, only part of the selected rounds can be scored and
    agreement is not expected: the scored part is not a fair sample.
    """
    from .replay.synth import PROFILES
    from .runner import run_condition

    cfg = _profile_config(entry["profile"])
    if cfg is None:
        return None
    run = run_condition(f"holdout_crosscheck_{entry['profile']}", cfg, sessions, CROSS_CHECK_SEED, engine=engine, n_paths=0, save=False)
    r = run["summary"]["return_per_initial_wager"]
    e, h = entry["exploration"]["net_per_wager_selected"], entry["holdout"]["net_per_wager_selected"]
    wagers = e["wagers"] + h["wagers"]
    if not wagers or e.get("lo") is None or h.get("lo") is None or r["ratio"] is None:
        return None
    we, wh = e["wagers"] / wagers, h["wagers"] / wagers
    se = math.hypot(we * (e["hi"] - e["lo"]) / 3.92, wh * (h["hi"] - h["lo"]) / 3.92)
    pooled = (e["net"] + h["net"]) / wagers
    prof = PROFILES[entry["profile"]]
    partial = bool(prof["sloppy_ppm"] or prof["sit_out_ppm"])
    return {
        "simulator": {"net_per_wager": r["ratio"], "lo": r["lo"], "hi": r["hi"], "se": r["se"], "sessions": sessions, "seed": CROSS_CHECK_SEED,
                      "selected_share_of_rounds": run["summary"]["selected_fraction"]["ratio"], "config": cfg.to_dict()},
        "replay_all_shoes": {"net_per_wager": pooled, "se": se, "lo": pooled - 1.96 * se, "hi": pooled + 1.96 * se, "wagers": wagers,
                             "selected_share_of_rounds": (entry["exploration"]["rounds_selected"] + entry["holdout"]["rounds_selected"])
                             / max(1, entry["exploration"]["rounds"] + entry["holdout"]["rounds"])},
        "difference": two_sample_z(pooled, se, r["ratio"], r["se"]),
        "agreement_expected": not partial,
        "note": ("Only rounds where the recorded seat followed the frozen tables are scored. A misplay can only happen on a hand that "
                 "needs a decision, so the scored rounds are not a fair sample and need not match the simulator.") if partial else None,
    }


def _pool_split(parts: list, n_boot: int, seed: int) -> dict:
    from .replay.report import _CAL_EDGES, _STAT_KEYS, FRESH_SHOE_P_HIGH, _bootstrap

    per_shoe = np.vstack([p["matrix"] for p in parts]) if parts else np.zeros((0, len(_STAT_KEYS)))
    col = {k: i for i, k in enumerate(_STAT_KEYS)}
    totals = {k: float(per_shoe[:, i].sum()) for k, i in col.items()}
    boot = _bootstrap(per_shoe, n_boot, seed)
    reasons = Counter()
    cal = [[0, 0, 0.0] for _ in range(len(_CAL_EDGES) - 1)]
    bias = {"scored": [0, 0.0, 0, 0, 0], "unknown": [0, 0.0, 0, 0, 0]}
    for p in parts:
        reasons.update(p["reasons"])
        for b, c in enumerate(p["cal"]):
            for j in range(3):
                cal[b][j] += c[j]
        for name in bias:
            for j in range(5):
                bias[name][j] += p["bias"][name][j]
    selected = sum(p["selected"] for p in parts)
    rounds = sum(p["rounds"] for p in parts)
    # one row per recording, for a period-by-period view of the same statistic
    by_recording = []
    for p in parts:
        t = p["matrix"].sum(axis=0) if len(p["matrix"]) else np.zeros(len(_STAT_KEYS))
        by_recording.append([int(t[col["n_sel"]]), round(float(t[col["net_sel"]]), 1), int(t[col["n_non"]]), round(float(t[col["net_non"]]), 1),
                             int(t[col["k_sel"]]), int(t[col["m_sel"]])])

    def bias_row(v):
        return {"rounds": v[0], "mean_model_probability": (v[1] / v[2]) if v[2] else None, "first_card_high": wilson(v[3], v[4])}

    return {
        "shoes": int(per_shoe.shape[0]), "rounds": rounds, "rounds_selected": selected,
        "selected_fraction": wilson(selected, rounds),
        "selected_rounds_scored": int(totals["n_sel"]), "selected_rounds_outcome_unknown": selected - int(totals["n_sel"]),
        "unknown_reasons": dict(reasons),
        "scored_selected_wagers_per_shoe": (totals["n_sel"] / per_shoe.shape[0]) if per_shoe.shape[0] else None,
        "rounds_per_shoe": (rounds / per_shoe.shape[0]) if per_shoe.shape[0] else None,
        "net_per_wager_selected": {"wagers": int(totals["n_sel"]), "net": totals["net_sel"], **boot["net_per_wager_selected"]},
        "net_per_wager_not_selected": {"wagers": int(totals["n_non"]), "net": totals["net_non"], **boot["net_per_wager_not_selected"]},
        "net_per_wager_every_round": {"wagers": int(totals["n_base"]), "net": totals["net_base"], **boot["net_per_wager_every_round"]},
        "selected_minus_not_selected": boot["selected_minus_not_selected"],
        "first_card_high_selected": {"observed": wilson(int(totals["k_sel"]), int(totals["m_sel"])), **boot["first_card_high_selected"]},
        "first_card_high_not_selected": {"observed": wilson(int(totals["k_non"]), int(totals["m_non"])), **boot["first_card_high_not_selected"]},
        "first_card_high_selected_minus_fresh_deck": boot["first_card_high_selected_minus_fresh_deck"],
        "first_card_high_selected_minus_not_selected": boot["first_card_high_selected_minus_not_selected"],
        "fresh_deck_probability": FRESH_SHOE_P_HIGH,
        "brier_model_minus_constant": boot["brier_model_minus_constant"],
        "calibration": [
            {"p_from": _CAL_EDGES[b], "p_to": _CAL_EDGES[b + 1], "rounds": c[0],
             "mean_model_probability": (c[2] / c[0]) if c[0] else None, "observed": wilson(c[1], c[0])}
            for b, c in enumerate(cal)
        ],
        "selection_bias_check": {"scored": bias_row(bias["scored"]), "outcome_unknown": bias_row(bias["unknown"])},
        "by_recording": {"columns": ["selected_wagers", "selected_net", "other_wagers", "other_net", "selected_first_card_high", "selected_first_cards"],
                         "rows": by_recording},
        "bootstrap_resamples": n_boot,
    }


def _map_jobs(jobs, workers: int):
    if workers <= 1 or len(jobs) <= 1:
        return [_recording_job(j) for j in jobs]
    try:
        from concurrent.futures import ProcessPoolExecutor

        with ProcessPoolExecutor(max_workers=workers) as pool:
            return list(pool.map(_recording_job, jobs, chunksize=1))
    except (OSError, ImportError, RuntimeError) as exc:  # no process pool on this machine: fall back to one process
        print(f"note: parallel workers unavailable ({exc}); continuing in one process")
        return [_recording_job(j) for j in jobs]


def run_synthetic_recordings(recordings: int, tables: int, shoes: int, n_boot: int, workers: int, engine: str = "auto",
                             cross_check_sessions: int = 0) -> dict:
    out = {
        "recordings_per_profile": recordings, "tables_per_recording": tables, "shoes_per_table": shoes,
        "holdout_fraction": 0.5, "split": "within each recording, chronological by whole shoe; the later half is reserved",
        "seed_base": RECORDING_SEED_BASE, "profiles": [],
    }
    for p_index, (profile, label, description) in enumerate(RECORDING_PROFILES):
        t0 = time.time()
        jobs = [(profile, RECORDING_SEED_BASE + 1000 * p_index + k, tables, shoes) for k in range(recordings)]
        results = _map_jobs(jobs, workers)
        infos = [r["info"] for r in results]
        entry = {
            "profile": profile, "label": label, "description": description,
            "source_ids": f"SYNTHETIC-{profile}-seed{jobs[0][1]} .. seed{jobs[-1][1]}",
            "events": sum(i["rows"] for i in infos),
            "shoes_total": sum(i["shoes_total"] for i in infos),
            "importer_rejections": sum(i["importer_rejections"] for i in infos),
            "replay_exclusions": sum(i["exclusions"] for i in infos),
            "unknown_boundary_rounds": sum(i["unknown_boundary_rounds"] for i in infos),
            "sealed_pass": {
                "shoes_left_sealed": sum(i["sealed_shoes"] for i in infos),
                "rounds_left_sealed": sum(i["sealed_rounds"] for i in infos),
                "holdout_rounds_or_decisions_visible_while_sealed": sum(i["holdout_rounds_or_decisions_visible_while_sealed"] for i in infos),
            },
            "exploration_identical_in_both_passes": all(i["exploration_identical_in_both_passes"] for i in infos),
            "exploration": _pool_split([r["exploration"] for r in results], n_boot, 4242 + p_index),
            "holdout": _pool_split([r["holdout"] for r in results], n_boot, 5252 + p_index),
            "elapsed_seconds": round(time.time() - t0, 1),
        }
        e, h = entry["exploration"], entry["holdout"]
        entry["exploration_vs_holdout"] = {}
        for key in ("net_per_wager_selected", "selected_minus_not_selected", "first_card_high_selected_minus_fresh_deck"):
            a, b = e[key], h[key]
            if a.get("lo") is not None and b.get("lo") is not None:
                se_a, se_b = (a["hi"] - a["lo"]) / 3.92, (b["hi"] - b["lo"]) / 3.92
                entry["exploration_vs_holdout"][key] = two_sample_z(b["point"], se_b, a["point"], se_a)
        entry["simulator_cross_check"] = simulator_cross_check(entry, cross_check_sessions, engine) if cross_check_sessions else None
        out["profiles"].append(entry)
    return out


# --------------------------------------------------------------- part C and planning


def run_real_recordings(paths, unlock: bool, n_boot: int) -> dict:
    if not paths:
        return {
            "status": "not tested",
            "reason": "No real recordings were supplied. Nothing in this project measures a real table.",
            "how_to_test": [
                "Record completed rounds in the event CSV format (docs/EVENT_SCHEMA.md).",
                "python -m bjlab replay your_file.csv            (earlier shoes only; later shoes stay sealed)",
                "python -m bjlab replay your_file.csv --unlock-holdout   (open the reserved shoes once)",
                "or: python -m bjlab holdout --recording your_file.csv [--unlock-holdout]",
            ],
        }
    from .replay.report import run_replay

    files = []
    for p in paths:
        p = Path(p)
        res = run_replay(p, ROOT / "runs" / f"holdout_{p.stem}", unlock_holdout=unlock, n_boot=n_boot)
        files.append({"file": str(p), "sha256": res["manifest"]["input_sha256"], "synthetic": res["manifest"]["synthetic"],
                      "sources": res["manifest"]["sources"], "summary": res["summary"]})
    real = [f for f in files if not f["synthetic"]]
    return {
        "status": ("replayed" if real else "not tested"),
        "reason": None if real else "Every supplied file is labelled SYNTHETIC; it is not evidence about a real table.",
        "holdout_unlocked": unlock, "files": files,
    }


def _n_for_proportion(p0: float, p1: float, power: float = 0.8, alpha: float = 0.05) -> float:
    if p1 == p0:
        return float("inf")
    za, zb = _norm_ppf(1 - alpha / 2), _norm_ppf(power)
    return ((za * math.sqrt(p0 * (1 - p0)) + zb * math.sqrt(p1 * (1 - p1))) / (p1 - p0)) ** 2


def planning(sim: dict, rec: dict) -> dict:
    """How much real recording the two tests would need, using effect sizes measured in the synthetic study.

    These are planning figures under the model's own assumptions.  If a real
    table differs from the model the true requirement is unknown.
    """
    table = next((p for p in rec["profiles"] if p["profile"] == "table_3seats"), None)
    ref = next((c for c in sim["conditions"] if c["key"] == "reference"), None)
    if not table or not ref:
        return {}
    per_wager_sd = ref["pooled"]["net_sd_per_session"] / math.sqrt(REFERENCE.target_wagers)
    per_wager_effect = ref["pooled"]["net"]["mean"] / REFERENCE.target_wagers
    pooled_k = table["exploration"]["first_card_high_selected"]["observed"]["k"] + table["holdout"]["first_card_high_selected"]["observed"]["k"]
    pooled_n = table["exploration"]["first_card_high_selected"]["observed"]["n"] + table["holdout"]["first_card_high_selected"]["observed"]["n"]
    shoes = table["exploration"]["shoes"] + table["holdout"]["shoes"]
    rounds = table["exploration"]["rounds"] + table["holdout"]["rounds"]
    selected = table["exploration"]["rounds_selected"] + table["holdout"]["rounds_selected"]
    if not (pooled_n and shoes and selected):
        return {}
    p1 = pooled_k / pooled_n
    sel_per_round = selected / rounds
    rounds_per_shoe = rounds / shoes

    def scale(n_selected: float) -> dict:
        r = n_selected / sel_per_round
        return {"selected_rounds": int(math.ceil(n_selected)), "rounds_observed": int(math.ceil(r)),
                "shoes": int(math.ceil(r / rounds_per_shoe)),
                "hours_at_assumed_pace": round(r / ASSUMED_ROUNDS_PER_HOUR, 0)}

    n_outcome = required_n_for_mean(per_wager_effect, per_wager_sd) if per_wager_effect else float("inf")
    n_first = _n_for_proportion(5 / 13, p1)
    return {
        "note": "Planning figures for 80% power at the two-sided 5% level, per data split, if a real table matched the model.",
        "assumed_rounds_per_hour": ASSUMED_ROUNDS_PER_HOUR,
        "inputs": {
            "net_per_wager_effect": per_wager_effect, "net_per_wager_sd": per_wager_sd,
            "first_card_high_on_selected_rounds": p1, "fresh_deck_probability": 5 / 13,
            "selected_share_of_rounds": sel_per_round, "rounds_per_shoe": rounds_per_shoe,
        },
        "outcome_test": {"what": "net per $1 wager on selected rounds differs from zero", **(scale(n_outcome) if math.isfinite(n_outcome) else {})},
        "first_card_test": {"what": "first exposed card is high more often than 5 in 13 on selected rounds", **(scale(n_first) if math.isfinite(n_first) else {})},
    }


# --------------------------------------------------------------- verdicts


def verdicts(sim: dict, rec: dict, real: dict) -> dict:
    cond = {c["key"]: c for c in sim["conditions"]}
    prof = {p["profile"]: p for p in rec["profiles"]}
    v = {}

    def sim_net(key, direction):
        n = cond[key]["pooled"]["net"]
        return {"result": _verdict(n["lo"], n["hi"], direction), "estimate": n["mean"], "lo": n["lo"], "hi": n["hi"],
                "sessions": cond[key]["pooled"]["sessions"]}

    v["S1"] = sim_net("reference", +1)
    d = cond["reference"]["pooled"]["selected_minus_control"]
    v["S2"] = {"result": _verdict(d["lo"], d["hi"], +1), "estimate": d["mean"], "lo": d["lo"], "hi": d["hi"], "sessions": d["n"]}
    v["S3"] = sim_net("ordinary", +1)
    v["S4"] = sim_net("ordinary_6to5", -1)

    def rec_stat(profile, key, direction=+1):
        b = prof[profile]["holdout"][key]
        return {"result": _verdict(b.get("lo"), b.get("hi"), direction), "estimate": b.get("point"), "lo": b.get("lo"), "hi": b.get("hi"),
                "shoes": prof[profile]["holdout"]["shoes"]}

    v["R1"] = rec_stat("table_3seats", "first_card_high_selected_minus_fresh_deck")
    v["R2"] = rec_stat("table_3seats", "selected_minus_not_selected")
    v["R3"] = rec_stat("table_3seats", "net_per_wager_selected")
    n1a = rec_stat("negative_control", "first_card_high_selected_minus_fresh_deck")
    n1b = rec_stat("negative_control", "selected_minus_not_selected")
    if n1a["lo"] is None or n1b["lo"] is None:
        n1 = "no interval (too little data)"
    elif n1a["result"] == "inconclusive" and n1b["result"] == "inconclusive":
        n1 = "as required: no effect found"
    else:
        n1 = "UNEXPECTED: an effect appeared where none exists (chance, about 1 time in 10 for two intervals, or a fault)"
    v["N1"] = {"result": n1, "first_card_effect": n1a, "selected_minus_not_selected": n1b}
    v["REAL"] = {"result": real["status"], "reason": real.get("reason")}

    leak = sum(p["sealed_pass"]["holdout_rounds_or_decisions_visible_while_sealed"] for p in rec["profiles"])
    same = all(p["exploration_identical_in_both_passes"] for p in rec["profiles"])
    checks = []
    for p in rec["profiles"]:
        c = p.get("simulator_cross_check")
        if c:
            checks.append({"profile": p["profile"], "label": p["label"], "z": c["difference"]["z"], "agreement_expected": c["agreement_expected"],
                           "replay": c["replay_all_shoes"]["net_per_wager"], "simulator": c["simulator"]["net_per_wager"]})
    expected = [c for c in checks if c["agreement_expected"]]
    v["cross_check"] = {
        "checks": checks,
        "result": ("not run" if not expected else
                   "agrees: replay matches the simulator within 3 standard errors" if all(abs(c["z"]) < 3 for c in expected) else
                   "DISAGREES: replay and simulator differ by more than 3 standard errors"),
    }
    v["protocol"] = {
        "reserved_rounds_visible_while_sealed": leak,
        "exploration_results_unchanged_by_opening_the_reserve": same,
        "result": "held" if (leak == 0 and same) else "BROKEN",
    }
    return v


def conclusion(v: dict, real: dict) -> list[str]:
    def s(key):
        return v[key]["result"]

    lines = [
        f"Unseen simulated sessions (fresh seeds): average net above zero in the reference model is {s('S1')}; "
        f"the gain over the shuffled control is {s('S2')}; the ordinary-table scenario at 3 to 2 is {s('S3')}; "
        f"a loss at 6 to 5 is {s('S4')}.",
        f"Unseen shoes of synthetic recordings: the first-card effect is {s('R1')}; selected rounds beating the other rounds is {s('R2')}; "
        f"net above zero on selected rounds is {s('R3')}.",
        f"Negative control: {v['N1']['result']}.",
        f"Holdout discipline: {v['protocol']['result']} "
        f"({v['protocol']['reserved_rounds_visible_while_sealed']} reserved rounds were visible while sealed).",
        f"Replay against simulator on the same table: {v['cross_check']['result']}.",
    ]
    partial = [c for c in v["cross_check"]["checks"] if not c["agreement_expected"]]
    for c in partial:
        lines.append(
            f"Partly scored recordings ({c['label']}): the scored rounds show {100 * c['replay']:+.2f} cents per dollar against "
            f"{100 * c['simulator']:+.2f} from the simulator ({c['z']:+.1f} standard errors apart). Rounds that can be scored are not a fair "
            "sample of selected rounds, so a result from a partly scored recording must not be read as the strategy's result."
        )
    if real["status"] == "replayed":
        lines.append("Real recordings were supplied and replayed; see the per-file results. Judge them by their own intervals and coverage.")
    else:
        lines.append(
            "Real recordings: NOT TESTED. Every number above comes from this project's own simulator, so it shows that the "
            "software is consistent with its own model and that its holdout procedure does not leak. It does not show that any "
            "real table matches the model, and it is not evidence that a casino game can be beaten."
        )
    return lines


# --------------------------------------------------------------- entry points


def run_holdout(full: bool, seed: int = 0, engine: str = "auto", recordings=None, unlock: bool = False, workers: int | None = None,
                sizes: dict | None = None) -> dict:
    """`seed` is ignored on purpose: this phase uses its own pre-declared seeds.

    `sizes` overrides the run sizes (used by the tests for a toy-sized study); such a run is labelled "custom".
    """
    mode = "full" if full else "fast"
    custom = sizes
    sizes = {
        "simulation_sessions_per_seed": 200_000 if full else 4_000,
        "recordings_per_profile": 160 if full else 2,
        "tables_per_recording": 5 if full else 4,
        "shoes_per_table": 50 if full else 25,
        "bootstrap_resamples": 2000,
    }
    if custom:
        sizes.update(custom)
        mode, full = "custom", False
    workers = workers if workers is not None else max(1, min(8, (os.cpu_count() or 2)))
    earlier = earlier_estimates()

    # 1. freeze everything on disk before any new data exists
    prereg = {
        "written_utc": now_utc(), "mode": mode,
        "frozen_strategy": strategy_fingerprint(),
        "hypotheses": HYPOTHESES,
        "seeds": {"fresh_simulation_seeds": list(FRESH_SEEDS), "seed_used_by_earlier_phases": EARLIER_SEED,
                  "recording_seed_base": RECORDING_SEED_BASE, "cross_check_seed": CROSS_CHECK_SEED},
        "cross_checks": [
            "Replay against simulator: for each recording type dealt from real shoes, net per wager on selected rounds measured by the "
            "replay engine is compared with the simulator's direct result for the same table. This checks the pipeline, not the strategy.",
        ],
        "sizes": sizes,
        "earlier_estimates": earlier,
        "brief_benchmark_selected_net": BRIEF_SELECTED_NET,
        "code_version": code_version(), "environment": environment(),
    }
    write_json(RESULTS / f"holdout_preregistration_{mode}.json", prereg)

    # 2. generate and evaluate the unseen data
    t0 = time.time()
    sim = run_fresh_seed_simulations(sizes["simulation_sessions_per_seed"], engine, earlier)
    t1 = time.time()
    rec = run_synthetic_recordings(sizes["recordings_per_profile"], sizes["tables_per_recording"], sizes["shoes_per_table"],
                                   sizes["bootstrap_resamples"], workers, engine, sizes["simulation_sessions_per_seed"])
    t2 = time.time()
    real = run_real_recordings(recordings or [], unlock, sizes["bootstrap_resamples"])
    v = verdicts(sim, rec, real)
    return {
        "mode": mode, "created_utc": now_utc(),
        "size_note": None if full else (
            "Fast mode is a smoke test. A few hundred shoes per recording type cannot support a conclusion, and any single "
            "interval misses the truth about 1 time in 20. Use --full for the real study."
        ),
        "preregistration": {"file": f"results/holdout_preregistration_{mode}.json", "written_utc": prereg["written_utc"],
                            "frozen_strategy_sha256": prereg["frozen_strategy"]["sha256"], "hypotheses": HYPOTHESES},
        "sizes": sizes, "workers": workers,
        "simulation_fresh_seeds": sim,
        "synthetic_recordings": rec,
        "real_recordings": real,
        "planning": planning(sim, rec),
        "verdicts": v,
        "conclusion": conclusion(v, real),
        "elapsed_seconds": {"simulation": round(t1 - t0, 1), "recordings": round(t2 - t1, 1)},
        "code_version": prereg["code_version"],
    }


def _iv(b: dict, scale: float = 1.0, fmt: str = "{:+.4f}") -> str:
    if b.get("point") is None and b.get("mean") is None:
        return "n/a"
    centre = b.get("point", b.get("mean"))
    text = fmt.format(scale * centre)
    if b.get("lo") is not None:
        text += f" [{fmt.format(scale * b['lo'])}, {fmt.format(scale * b['hi'])}]"
    return text


def print_holdout(res: dict) -> None:
    print(f"\nPhase 5 ({res['mode']}): does the result survive unseen data?")
    print(f"  strategy frozen (sha256 {res['preregistration']['frozen_strategy_sha256'][:16]}...) and hypotheses written to "
          f"{res['preregistration']['file']} before any new data was generated")

    sim = res["simulation_fresh_seeds"]
    print(f"\nA. Unseen simulated sessions: {len(sim['seeds'])} fresh seeds x {sim['sessions_per_seed']:,} sessions per condition "
          f"(earlier phases used seed {sim['earlier_seed']})")
    for c in sim["conditions"]:
        p = c["pooled"]
        print(f"  {c['label']}")
        print(f"     per seed: " + "  ".join(f"{r['net']['mean']:+.3f}" for r in c["replications"]))
        line = f"     pooled net ${_iv(p['net'])}   ahead {100 * p['ahead']['p']:.2f}%  behind {100 * p['behind']['p']:.2f}%"
        if c.get("earlier"):
            line += f"   earlier ${c['earlier']['net']['mean']:+.4f} (difference z {c['fresh_vs_earlier']['z']:+.2f})"
        print(line)
        if "selected_minus_control" in p:
            print(f"     selected minus shuffled control ${_iv(p['selected_minus_control'])}")

    rec = res["synthetic_recordings"]
    print(f"\nB. Unseen shoes of SYNTHETIC recordings ({rec['recordings_per_profile']} recordings x {rec['tables_per_recording']} tables x "
          f"{rec['shoes_per_table']} shoes per profile; {rec['split']})")
    for p in rec["profiles"]:
        print(f"  {p['label']}: {p['events']:,} events, {p['shoes_total']:,} shoes; sealed pass left {p['sealed_pass']['rounds_left_sealed']:,} rounds unread")
        for split in ("exploration", "holdout"):
            s = p[split]
            print(f"     {split:<11} {s['shoes']:>6} shoes  {s['rounds_selected']:>7} selected ({s['selected_rounds_scored']} scored)"
                  f"  net/wager selected {_iv(s['net_per_wager_selected'])}"
                  f"  minus others {_iv(s['selected_minus_not_selected'])}"
                  f"  first card high minus 5/13 {_iv(s['first_card_high_selected_minus_fresh_deck'], 100, '{:+.2f}')} pts")

    print("\n   Replay against the simulator's direct result for the same table (net per $1 wager, selected rounds):")
    for p in rec["profiles"]:
        c = p.get("simulator_cross_check")
        if c:
            print(f"     {p['label']:<40} replay {c['replay_all_shoes']['net_per_wager']:+.4f}  simulator {c['simulator']['net_per_wager']:+.4f}"
                  f"  gap {c['difference']['z']:+.2f} SE" + ("" if c["agreement_expected"] else "   (agreement not expected: partly scored)"))
    real = res["real_recordings"]
    print(f"\nC. Real recordings: {real['status'].upper()}" + (f" - {real['reason']}" if real.get("reason") else ""))

    pl = res.get("planning") or {}
    if pl:
        o, f = pl["outcome_test"], pl["first_card_test"]
        print(f"\nPlanning (if a real table matched the model; pace assumed {pl['assumed_rounds_per_hour']} rounds/hour):")
        if "selected_rounds" in o:
            print(f"  outcome test:    about {o['selected_rounds']:,} scored selected wagers = {o['rounds_observed']:,} rounds = {o['shoes']:,} shoes = {o['hours_at_assumed_pace']:,.0f} hours")
        if "selected_rounds" in f:
            print(f"  first-card test: about {f['selected_rounds']:,} selected rounds = {f['rounds_observed']:,} rounds = {f['shoes']:,} shoes = {f['hours_at_assumed_pace']:,.0f} hours")

    if res.get("size_note"):
        print(f"\nNOTE: {res['size_note']}")
    print("\nPre-declared tests:")
    v = res["verdicts"]
    for h in res["preregistration"]["hypotheses"]:
        r = v[h["id"]]
        extra = ""
        if r.get("estimate") is not None:
            extra = f"   estimate {r['estimate']:+.4f} [{r['lo']:+.4f}, {r['hi']:+.4f}]" if r.get("lo") is not None else f"   estimate {r['estimate']:+.4f}"
        print(f"  {h['id']:<5} {r['result']:<14} {h['claim']}{extra}")
    print("\nConclusion:")
    for line in res["conclusion"]:
        print(f"  - {line}")
