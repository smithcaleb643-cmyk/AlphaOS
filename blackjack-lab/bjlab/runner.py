"""Run one simulated condition and record its provenance."""
from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np

from . import core
from .manifest import code_version, environment, now_utc, sha256_bytes, write_json
from .rules import SimConfig
from .sim import NFIELDS, run_sessions
from .summary import summarize

ROOT = Path(__file__).resolve().parent.parent
RUNS_DIR = ROOT / "runs"


def pick_engine(engine: str) -> str:
    if engine == "auto":
        if core.available():
            return "core"
        print("note: no C++ compiler found; using the slow pure-Python engine", file=sys.stderr)
        return "python"
    if engine == "core":
        core.build()
    return engine


def simulate(cfg: SimConfig, sessions: int, seed: int, engine: str = "auto", n_paths: int = 0, first: int = 0, threads: int = 0):
    """Return (records int32[n,16], paths int32[n_paths,target] or None, engine used, seconds)."""
    cfg.validate()
    engine = pick_engine(engine)
    t0 = time.time()
    if engine == "core":
        recs, paths, _ = core.run_sim(cfg, sessions, seed, first=first, threads=threads, n_paths=n_paths)
    else:
        rec_list, path_list = run_sessions(cfg, seed, sessions, first=first, n_paths=n_paths)
        recs = np.array(rec_list, dtype=np.int32).reshape(-1, NFIELDS)
        paths = None
        if n_paths:
            paths = np.full((len(path_list), cfg.target_wagers), core.PATH_EMPTY, dtype=np.int32)
            for i, p in enumerate(path_list):
                paths[i, : len(p)] = p
    return recs, paths, engine, time.time() - t0


def run_condition(
    name: str, cfg: SimConfig, sessions: int, seed: int, engine: str = "auto",
    n_paths: int = 2000, first: int = 0, save: bool = True, threads: int = 0,
) -> dict:
    """Simulate, summarise and (optionally) store records + manifest under runs/<name>/."""
    recs, paths, engine, seconds = simulate(cfg, sessions, seed, engine, min(n_paths, sessions), first, threads)
    raw = np.ascontiguousarray(recs.astype("<i4")).tobytes()
    manifest = {
        "name": name,
        "created_utc": now_utc(),
        "engine": engine,
        "config": cfg.to_dict(),
        "seeds": {
            "master_seed": seed,
            "first_session": first,
            "sessions": sessions,
            "scheme": "PCG32 per session; streams 0 shoe, 1 shuffled control, 2 observer misses, 3 mid-shoe join",
        },
        "code_version": code_version(),
        "environment": environment(),
        "data": {
            "records_file": "sessions.i32",
            "records_format": f"little-endian int32, {NFIELDS} fields per session (see bjlab/sim.py FIELDS)",
            "records_sha256": sha256_bytes(raw),
            "sessions": int(len(recs)),
        },
        "elapsed_seconds": round(seconds, 2),
    }
    summary = summarize(recs, cfg, paths)
    if save:
        run_dir = RUNS_DIR / name
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "sessions.i32").write_bytes(raw)
        write_json(run_dir / "manifest.json", manifest)
        write_json(run_dir / "summary.json", summary)
    return {"manifest": manifest, "summary": summary, "recs": recs, "paths": paths}
