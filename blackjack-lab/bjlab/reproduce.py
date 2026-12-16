"""Phase 1: reproduce the frozen experiment and check it three independent ways.

A. The frozen program's saved output against the table printed in the brief.
B. Shared cards: the independent core on the frozen program's random streams
   must match the frozen output row for row.
C. Independent randomness: the independent core with its own generator must
   agree statistically.
"""
from __future__ import annotations

import math
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np

from . import core
from .manifest import sha256_file
from .reference import (
    BENCHMARK,
    BENCHMARK_OBSERVED,
    FROZEN_OUTPUT,
    FROZEN_SOURCE,
    FROZEN_SOURCE_SHA256,
    MODEL_NAMES,
    aggregate_rows,
    compare_rows,
    frozen_rows,
    model_columns,
    rows_from_refstream,
)
from .rules import REFERENCE
from .runner import run_condition
from .sim import IDX
from .stats import mean_ci, paired_diff, two_sample_z, wilson


def check_fixture_against_brief() -> dict:
    agg = aggregate_rows(frozen_rows())
    rows = []
    ok = True
    for model, bench in BENCHMARK.items():
        a = agg[model]
        got = {"mean": round(a["mean"], 4), "ahead": round(100 * a["ahead"], 2), "behind": round(100 * a["behind"], 2), "low": round(100 * a["low"], 2)}
        match = all(got[k] == bench[k] for k in got)
        ok &= match
        rows.append({
            "model": model, "name": MODEL_NAMES[model], "frozen_output": got,
            "brief": {k: bench[k] for k in got}, "matches_to_printed_precision": match,
            "sd": a["sd"], "se": a["se"], "ci95": [a["mean"] - 1.96 * a["se"], a["mean"] + 1.96 * a["se"]],
            "sessions_below_one_dollar": a["zero"],
        })
    observed = agg[1]["observed_mean"]
    return {
        "frozen_source_sha256": sha256_file(FROZEN_SOURCE),
        "frozen_source_sha256_expected": FROZEN_SOURCE_SHA256,
        "frozen_source_unmodified": sha256_file(FROZEN_SOURCE) == FROZEN_SOURCE_SHA256,
        "fixture": FROZEN_OUTPUT.name,
        "models": rows,
        "observed_rounds_mean": observed,
        "observed_matches_brief": round(observed, 6) == BENCHMARK_OBSERVED,
        "all_match": ok and round(observed, 6) == BENCHMARK_OBSERVED,
    }


def rerun_frozen_program() -> dict:
    """Compile and run reference/equal.cpp here and compare with the stored output."""
    compilers = core._candidates()
    if not compilers:
        return {"status": "unverified", "reason": "no C++ compiler on PATH"}
    tmp = Path(tempfile.mkdtemp(prefix="bjlab_frozen_"))
    exe = tmp / ("equal.exe" if os.name == "nt" else "equal")
    try:
        built = None
        for compiler in compilers:
            name = Path(compiler).name.lower()
            if name in ("cl", "cl.exe"):
                attempts = [[compiler, "/nologo", "/O2", "/std:c++17", "/EHsc", "/openmp", str(FROZEN_SOURCE), f"/Fe:{exe}", f"/Fo:{tmp}{os.sep}"]]
            else:
                attempts = [
                    [compiler, "-O3", "-std=c++17", "-fopenmp", str(FROZEN_SOURCE), "-o", str(exe)],
                    [compiler, "-O3", "-std=c++17", str(FROZEN_SOURCE), "-o", str(exe)],  # single-threaded fallback
                ]
            for cmd in attempts:
                proc = subprocess.run(cmd, capture_output=True, text=True)
                if proc.returncode == 0 and exe.exists():
                    built = cmd
                    break
            if built:
                break
        if not built:
            return {"status": "unverified", "reason": "the frozen source did not compile with the available compiler"}
        proc = subprocess.run([str(exe)], capture_output=True, text=True)
        if proc.returncode != 0:
            return {"status": "failed", "reason": f"frozen program exited with {proc.returncode}: {proc.stderr[:300]}"}
        out_path = tmp / "rows.txt"
        out_path.write_text(proc.stdout)
        cmp = compare_rows(frozen_rows(out_path), frozen_rows())
        identical = cmp["rows_identical"] == 32 and cmp["rows_compared"] == 32
        return {
            "status": "identical" if identical else "differs",
            "command": " ".join(str(c) for c in built),
            "rows_identical": cmp["rows_identical"],
            "note": None if identical else (
                "Output differs from the stored GCC/Linux output. This is expected when the C++ standard "
                "library implements uniform_int_distribution differently (for example MSVC); compare statistically."
            ),
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def shared_cards_check(full: bool) -> dict:
    if not core.available():
        return {"status": "unverified", "reason": "no C++ compiler: compiled core not built"}
    runs = 8 if full else 1
    recs, summary = core.run_refstream(runs=runs)
    mine = rows_from_refstream(recs)
    frozen = {k: v for k, v in frozen_rows().items() if k[0] < runs}
    cmp = compare_rows(mine, frozen)
    flagged = int((recs[:, :, IDX["flags"]] != 0).sum())
    return {
        "status": "identical" if not cmp["mismatches"] else "differs",
        "runs": runs,
        "sessions": int(recs.shape[0] * recs.shape[1]),
        "rounds_dealt": int(summary["sum_observed"]),
        "rows_compared": cmp["rows_compared"],
        "rows_identical": cmp["rows_identical"],
        "mismatches": cmp["mismatches"][:5],
        "sessions_touching_a_bankroll_limit": flagged,
        "elapsed_seconds": summary["elapsed_sec"],
    }


def independent_check(sessions: int, seed: int, engine: str, name: str) -> dict:
    run = run_condition(name, REFERENCE, sessions, seed, engine=engine)
    recs = run["recs"]
    n = len(recs)
    frozen = aggregate_rows(frozen_rows())
    models = []
    worst_z = 0.0
    for model, (_obs, net) in model_columns(recs).items():
        bal = 100.0 + net / 10.0
        m = mean_ci(bal)
        f = frozen[model]
        zmean = two_sample_z(m["mean"], m["se"], f["mean"], f["se"])
        props = {}
        for key, mask in (("ahead", bal > 100), ("behind", bal < 100), ("low", bal <= 90)):
            w = wilson(int(mask.sum()), n)
            pf = f[key]
            se = math.sqrt(w["p"] * (1 - w["p"]) / n + pf * (1 - pf) / f["n"])
            z = (w["p"] - pf) / se if se > 0 else 0.0
            props[key] = {"mine": w, "frozen": pf, "z": z}
            worst_z = max(worst_z, abs(z))
        worst_z = max(worst_z, abs(zmean["z"]))
        models.append({
            "model": model, "name": MODEL_NAMES[model], "mine": m, "frozen_mean": f["mean"], "frozen_se": f["se"],
            "brief_mean": BENCHMARK[model]["mean"], "difference": zmean, "proportions": props,
        })
    observed = mean_ci(recs[:, IDX["observed"]])
    # the frozen output has no variance for observed rounds; borrow this sample's spread for both sides
    se_obs = math.hypot(observed["se"], observed["sd"] / math.sqrt(frozen[1]["n"]))
    z_obs = (observed["mean"] - frozen[1]["observed_mean"]) / se_obs
    worst_z = max(worst_z, abs(z_obs))
    cols = model_columns(recs)
    return {
        "sessions": n,
        "seed": seed,
        "engine": run["manifest"]["engine"],
        "manifest": {k: run["manifest"][k] for k in ("name", "created_utc", "seeds", "code_version", "data", "elapsed_seconds")},
        "models": models,
        "observed_rounds": {"mine": observed, "frozen": frozen[1]["observed_mean"], "z": z_obs},
        "largest_abs_z": worst_z,
        "comparisons": 4 * 4 + 1,
        "consistent_at_3_sigma": worst_z < 3.0,
        "paired": {
            "selected_minus_shuffled_control": paired_diff(cols[1][1] / 10.0, cols[2][1] / 10.0),
            "selected_minus_first_100_rounds": paired_diff(cols[1][1] / 10.0, cols[0][1] / 10.0),
            "cost_of_six_to_five": paired_diff(cols[1][1] / 10.0, cols[3][1] / 10.0),
            "first_100_rounds_minus_shuffled_control": paired_diff(cols[0][1] / 10.0, cols[2][1] / 10.0),
        },
        "summary": run["summary"],
    }


def reproduce(full: bool, seed: int = 20240229, engine: str = "auto", sessions: int | None = None, rerun_frozen: bool = False) -> dict:
    n = sessions or (500_000 if full else 20_000)
    result = {
        "mode": "full" if full else "fast",
        "A_frozen_output_vs_brief": check_fixture_against_brief(),
        "A2_frozen_program_rerun": rerun_frozen_program() if rerun_frozen else {"status": "not run", "reason": "pass --rerun-frozen"},
        "B_shared_cards": shared_cards_check(full),
        "C_independent_randomness": independent_check(n, seed, engine, "reproduce_full" if full else "reproduce_fast"),
    }
    return result
