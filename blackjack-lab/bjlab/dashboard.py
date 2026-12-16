"""Phase 4: build the local dashboard.

The dashboard is one self-contained HTML file.  It embeds the numbers from the
saved result files, draws its own charts and loads nothing from the network,
so it opens from disk in any browser.

It only shows what the result files contain.  A section whose result file is
missing says so instead of showing a placeholder number.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import __version__
from .manifest import finite, now_utc, sha256_file, source_tree_sha256

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results"
TEMPLATE = Path(__file__).resolve().parent / "dashboard_template.html"


def load_result(name: str):
    """Return (data, mode, path) for the best available result file, preferring the full-size run."""
    for mode in ("full", "fast"):
        path = RESULTS / f"{name}_{mode}.json"
        if path.exists():
            try:
                return json.loads(path.read_text(encoding="utf-8")), mode, path
            except ValueError:
                continue
    return None, None, None


def _r(x, nd=4):
    return None if x is None else round(float(x), nd)


def _ci(d: dict, key: str = "mean", nd: int = 4) -> dict:
    return {"est": _r(d.get(key), nd), "lo": _r(d.get("lo"), nd), "hi": _r(d.get("hi"), nd)}


def _scenario(sc: dict) -> dict:
    s = sc["summary"]
    out = {
        "key": sc["key"], "group": sc["group"], "label": sc["label"], "description": sc["description"],
        "sessions": s["sessions"], "limit": s["observation_limit"],
        "net": {**_ci(s["net"]), "median": _r(s["net"]["median"], 2), "p05": _r(s["net"]["p05"], 2), "p95": _r(s["net"]["p95"], 2),
                "sd": _r(s["net"]["sd"], 3)},
        "ahead": _ci(s["ahead"], "p", 5), "tied": _ci(s["tied"], "p", 5), "behind": _ci(s["behind"], "p", 5),
        "down10": _ci(s["down_10_or_more"], "p", 5),
        "observed": {**_ci(s["observed_rounds"], nd=1), "median": _r(s["observed_rounds"]["median"], 0), "p95": _r(s["observed_rounds"]["p95"], 0)},
        "scored": _r(s["scored_wagers"]["mean"], 2),
        "per100w": _ci(s["net_per_100_scored_wagers"], "ratio"),
        "per100r": _ci(s["net_per_100_observed_rounds"], "ratio"),
        "wagered": _r(s["money_wagered"]["mean"], 2),
        "per_dollar": _ci(s["return_per_dollar_committed"], "ratio", 5),
        "dd": {k: _r(s["max_drawdown"].get(k), 1) for k in ("mean", "median", "p90", "p95", "p99", "max")},
        "lowest": {k: _r(v, 1) for k, v in s["lowest_balance"].items()},
        "incomplete": _r(s["incomplete"]["sessions"]["p"], 5), "never_bet": _r(s["incomplete"]["never_bet"]["p"], 5),
        "refused": s["bankroll_affected"]["action_refused_sessions"], "broke": s["bankroll_affected"]["stopped_below_one_dollar"],
        "hist_net": s["histogram_net"], "hist_dd": s["histogram_max_drawdown"], "hist_obs": s["histogram_observed"],
        "same_cards": sc.get("table_cards_identical_to_baseline"),
    }
    paths = s.get("balance_paths")
    if paths:
        out["paths"] = {"n": paths["sessions_in_sample"], "start": paths["start"],
                        "bands": {k: paths["bands"][k] for k in ("p05", "p25", "p50", "p75", "p95")},
                        "samples": paths["samples"][:5]}
    fw = s.get("fixed_window", {})
    if "play_every_round" in fw:
        out["window"] = {
            "rounds": fw["observed_rounds"],
            "selected": {"net": _ci(fw["selected"]["net"]), "wagers": _r(fw["selected"]["wagers"]["mean"], 2),
                         "no_bet": _r(fw["selected"]["sessions_with_no_bet"]["p"], 4)},
            "every_round": {"net": _ci(fw["play_every_round"]["net"])},
            "diff": _ci(fw["selected_minus_play_every_round"]),
        }
    if "selected_minus_shuffled_control" in s:
        out["vs_control"] = _ci(s["selected_minus_shuffled_control"])
        out["control_net"] = _ci(s["shuffled_control"]["net"])
    if "six_to_five_derived" in s:
        out["cost_6to5"] = _ci(s["six_to_five_derived"]["paired_cost_of_six_to_five"])
    if "vs_baseline" in sc:
        out["vs_baseline"] = _ci(sc["vs_baseline"]["net"])
    return out


def _reproduction(rep: dict) -> dict:
    a, b, c = rep["A_frozen_output_vs_brief"], rep["B_shared_cards"], rep["C_independent_randomness"]
    models = []
    for fa, mc in zip(a["models"], c["models"]):
        mine = mc["mine"]
        models.append({
            "model": fa["model"], "name": mc["name"],
            "brief": fa["brief"], "frozen": {k: _r(v, 4) for k, v in fa["frozen_output"].items()},
            "frozen_matches_brief": fa["matches_to_printed_precision"],
            "mine": {"mean": _r(mine["mean"]), "lo": _r(mine["lo"]), "hi": _r(mine["hi"])},
            "diff": {"est": _r(mc["difference"]["diff"]), "lo": _r(mc["difference"]["diff"] - 1.96 * mc["difference"]["se"]),
                     "hi": _r(mc["difference"]["diff"] + 1.96 * mc["difference"]["se"]), "z": _r(mc["difference"]["z"], 2)},
            "ahead": _r(100 * mc["proportions"]["ahead"]["mine"]["p"], 2), "behind": _r(100 * mc["proportions"]["behind"]["mine"]["p"], 2),
            "low": _r(100 * mc["proportions"]["low"]["mine"]["p"], 2),
        })
    return {
        "frozen_unmodified": a["frozen_source_unmodified"], "frozen_sha256": a["frozen_source_sha256"],
        "all_match_brief": a["all_match"], "observed_frozen": a["observed_rounds_mean"],
        "rerun": rep["A2_frozen_program_rerun"]["status"],
        "shared": {k: b.get(k) for k in ("status", "sessions", "rounds_dealt", "rows_compared", "rows_identical", "sessions_touching_a_bankroll_limit", "reason")},
        "independent": {"sessions": c["sessions"], "seed": c["seed"], "engine": c["engine"], "largest_abs_z": _r(c["largest_abs_z"], 2),
                        "comparisons": c["comparisons"], "consistent": c["consistent_at_3_sigma"],
                        "observed": {"mine": _r(c["observed_rounds"]["mine"]["mean"], 2), "frozen": _r(c["observed_rounds"]["frozen"], 2),
                                     "z": _r(c["observed_rounds"]["z"], 2)}},
        "models": models,
        "paired": {k: _ci(v) for k, v in c["paired"].items()},
    }


def _sample_replay() -> dict | None:
    """Replay the bundled synthetic sample in memory (no files written, no unlock logged)."""
    path = ROOT / "data" / "sample_events.csv"
    if not path.exists():
        return None
    from .replay.importer import read_events
    from .replay.report import analyse, load_rule_sets, replay_streams

    imp = read_events(path)
    raw = replay_streams(imp, rule_sets=load_rule_sets(None), unlock_holdout=True, audit_rounds=1)
    summ = analyse(raw, imp, unlock_holdout=True, n_boot=0)
    sources = sorted({k[0] for k in imp.streams})
    out = {"file": "data/sample_events.csv", "sha256": sha256_file(path), "sources": sources,
           "synthetic": all(s.upper().startswith("SYNTHETIC") for s in sources), "data": summ["data"],
           "exclusions": summ["exclusions"]["count"], "audit": raw["audit"][:1], "splits": {}}
    for split in ("exploration", "holdout"):
        s = summ[split]
        b = s["outcomes"]["bankroll"]
        out["splits"][split] = {
            "shoes": s["coverage"]["shoes_with_confirmed_boundary"], "rounds": s["coverage"]["rounds_with_confirmed_boundary"],
            "selected": s["coverage"]["rounds_selected"], "scored": s["coverage"]["selected_rounds_scored"],
            "path": [b["start"]] + b["path"], "final": b["final_balance"], "max_drawdown": b["max_drawdown"],
            "caution": s["resampling"]["caution"],
        }
    return out


def build_data() -> dict:
    from .report import evidence, followup_sentence, load_followup

    current = source_tree_sha256()
    files = []
    data = {"generated_utc": now_utc(), "version": __version__, "source_sha256": current}

    def provenance(name, res, mode, path, code):
        files.append({
            "name": name, "file": f"results/{path.name}", "mode": mode,
            "created": res.get("created_utc") or (code or {}).get("created_utc"),
            "same_code": (code or {}).get("source_tree_sha256") == current if code else None,
        })

    rep, mode, path = load_result("reproduction")
    if rep:
        data["reproduction"] = _reproduction(rep)
        data["reproduction"]["mode"] = mode
        m = rep["C_independent_randomness"]["manifest"]
        provenance("Phase 1 reproduction", {"created_utc": m.get("created_utc")}, mode, path, m.get("code_version"))

    st, mode, path = load_result("stress")
    if st:
        data["stress"] = {"mode": mode, "sessions": st["sessions_per_scenario"], "seed": st["seed"], "limit": st["observation_limit"],
                          "scenarios": [_scenario(sc) for sc in st["scenarios"]]}
        provenance("Phase 3 stress tests", st, mode, path, st.get("code_version"))

    ho, mode, path = load_result("holdout")
    if ho:
        data["holdout"] = ho
        provenance("Phase 5 unseen data", ho, mode, path, ho.get("code_version"))

    te, mode, path = load_result("tests")
    if te:
        data["tests"] = {k: te.get(k) for k in ("mode", "created_utc", "tests", "passed", "failed", "skipped", "seconds", "command", "by_file", "exit_code")}
        provenance("Automated tests", te, mode, path, te.get("code_version"))

    data["sample_replay"] = _sample_replay()
    data["files"] = files
    fu = load_followup(RESULTS)
    if fu:
        data["followup"] = {k: fu.get(k) for k in ("created_utc", "verdict", "rule_written_before_the_followup_data_existed",
                                                   "study_recordings_with_ground_truth", "followup_new_recordings")}
        provenance("Negative-control follow-up", fu, f"{fu['followup_new_recordings']['recordings']} new recordings",
                   RESULTS / "followup_negative_control.json", fu.get("code_version"))
    data["followup_sentence"] = followup_sentence(ho, fu)
    data["evidence"] = evidence({"reproduction": rep, "stress": st, "holdout": ho, "tests": te, "followup": fu})
    return data


def build_dashboard(out: Path | None = None) -> Path:
    out = Path(out) if out else ROOT / "dashboard.html"
    data = finite(build_data())
    payload = json.dumps(data, separators=(",", ":"), allow_nan=False, default=_default)
    payload = payload.replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    html = TEMPLATE.read_text(encoding="utf-8").replace("/*__DATA__*/null", payload)
    out.write_text(html, encoding="utf-8", newline="\n")
    return out


def _default(o):
    import numpy as np

    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.floating):
        return float(o)
    if isinstance(o, np.ndarray):
        return o.tolist()
    raise TypeError(f"not JSON serialisable: {type(o)}")
