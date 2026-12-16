"""The frozen benchmark: the brief's table and the frozen program's raw output.

`reference/equal.cpp` is the brief's C++ source, byte for byte.  Its output on
this project's build machine (GCC 13.3, Linux, assertions on) is stored in
`reference/equal_output_gcc13_linux.txt`.  Row fields: run, model, sessions,
observed rounds, sessions ahead, sessions behind, sessions at $90 or less,
sessions below $1, sum of balances, sum of squared balances.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from .sim import IDX

ROOT = Path(__file__).resolve().parent.parent
FROZEN_SOURCE = ROOT / "reference" / "equal.cpp"
FROZEN_OUTPUT = ROOT / "reference" / "equal_output_gcc13_linux.txt"
FROZEN_SOURCE_SHA256 = "462e6647bebb863d41f88fa16455fb2786cd8a19b7d629557a759153a6a366f3"

MODEL_NAMES = {
    0: "First 100 rounds of the original shoe sequence",
    1: "Selected rounds, 3 to 2",
    2: "Independent shuffled hands at the selected times",
    3: "Same selected rounds, payout changed to 6 to 5",
}

# Section 3 of the brief, as printed.
BENCHMARK = {
    0: {"mean": 99.5981, "ahead": 47.56, "behind": 50.72, "low": 20.88},
    1: {"mean": 101.3335, "ahead": 53.70, "behind": 44.52, "low": 16.40},
    2: {"mean": 99.6131, "ahead": 47.71, "behind": 50.56, "low": 20.88},
    3: {"mean": 99.7332, "ahead": 48.54, "behind": 50.71, "low": 19.42},
}
BENCHMARK_OBSERVED = 721.290516
BENCHMARK_SESSIONS = 500_000


def frozen_rows(path: Path | None = None) -> dict:
    """{(run, model): [n, observed, ahead, behind, low, zero, total, squared]}"""
    rows = {}
    for line in Path(path or FROZEN_OUTPUT).read_text().splitlines():
        p = line.split()
        if len(p) != 10:
            continue
        rows[(int(p[0]), int(p[1]))] = [int(x) for x in p[2:8]] + [float(p[8]), float(p[9])]
    return rows


def aggregate_rows(rows: dict) -> dict:
    """Sum the eight runs of each model and derive the usual statistics."""
    out = {}
    for model in sorted({m for _r, m in rows}):
        parts = [v for (r, m), v in sorted(rows.items()) if m == model]
        n = sum(p[0] for p in parts)
        total = sum(p[6] for p in parts)
        squared = sum(p[7] for p in parts)
        mean = total / n
        var = max(0.0, squared / n - mean * mean) * n / (n - 1)
        out[model] = {
            "n": n,
            "observed_mean": sum(p[1] for p in parts) / n,
            "mean": mean,
            "sd": math.sqrt(var),
            "se": math.sqrt(var / n),
            "ahead": sum(p[2] for p in parts) / n,
            "behind": sum(p[3] for p in parts) / n,
            "low": sum(p[4] for p in parts) / n,
            "zero": sum(p[5] for p in parts),
        }
    return out


def _fill_benchmark_se() -> None:
    try:
        agg = aggregate_rows(frozen_rows())
    except OSError:
        return
    for model, stats in agg.items():
        BENCHMARK[model]["se"] = stats["se"]
        BENCHMARK[model]["sd"] = stats["sd"]


_fill_benchmark_se()


def model_columns(recs: np.ndarray) -> dict:
    """Map session records onto the brief's four models: {model: (observed, net tenths)}."""
    recs = recs.astype(np.int64)
    observed = recs[:, IDX["observed"]]
    net = recs[:, IDX["net"]]
    return {
        0: (np.full(len(recs), 100, dtype=np.int64), recs[:, IDX["reg_net"]]),
        1: (observed, net),
        2: (observed, recs[:, IDX["ctl_net"]]),
        3: (observed, net - 3 * recs[:, IDX["natural_wins"]]),
    }


def rows_from_refstream(recs3d: np.ndarray, start_tenths: int = 1000) -> dict:
    """Turn core records (runs x trials x fields) into rows shaped like the frozen output."""
    rows = {}
    for run in range(recs3d.shape[0]):
        for model, (obs, net) in model_columns(recs3d[run]).items():
            cash = start_tenths + net  # tenths of a dollar, exact
            rows[(run, model)] = [
                int(len(cash)),
                int(obs.sum()),
                int((cash > start_tenths).sum()),
                int((cash < start_tenths).sum()),
                int((cash <= 900).sum()),
                int((cash < 10).sum()),
                float(cash.sum()) / 10.0,
                float((cash * cash).sum()) / 100.0,
            ]
    return rows


def compare_rows(mine: dict, frozen: dict) -> dict:
    """Exact comparison used by the reproduction report."""
    mismatches = []
    for key, want in sorted(frozen.items()):
        got = mine.get(key)
        if got is None:
            mismatches.append({"row": key, "reason": "missing"})
            continue
        ints_ok = got[:6] == want[:6]
        floats_ok = math.isclose(got[6], want[6], rel_tol=1e-9) and math.isclose(got[7], want[7], rel_tol=1e-9)
        if not (ints_ok and floats_ok):
            mismatches.append({"row": key, "mine": got, "frozen": want})
    return {"rows_compared": len(frozen), "rows_identical": len(frozen) - len(mismatches), "mismatches": mismatches}
