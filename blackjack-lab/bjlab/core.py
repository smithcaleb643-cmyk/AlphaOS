"""Build and call the compiled core (core/bjcore.cpp).

The core is a plain executable driven by key=value arguments, so no Python
build tooling is needed: any C++17 compiler on PATH will do (g++, clang++ or
MSVC's cl).  Set BJLAB_CXX to force a particular compiler.  Set BJLAB_NO_CORE=1
to behave as if no compiler were installed (everything then runs on the
pure-Python engine).
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

from .rules import SimConfig
from .sim import NFIELDS

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "core" / "bjcore.cpp"
BUILD_DIR = ROOT / "build"
EXE = BUILD_DIR / ("bjcore.exe" if os.name == "nt" else "bjcore")
BUILD_INFO = BUILD_DIR / "bjcore.buildinfo.json"

PATH_EMPTY = -(2**31)


class CoreUnavailable(RuntimeError):
    pass


def source_sha256() -> str:
    return hashlib.sha256(SOURCE.read_bytes()).hexdigest()


def _candidates() -> list[str]:
    forced = os.environ.get("BJLAB_CXX")
    if forced:
        return [forced]
    return [c for c in ("g++", "clang++", "cl") if shutil.which(c)]


def _compile_commands(compiler: str, exe: Path) -> list[list[str]]:
    """Command lines to try, in order, for one compiler."""
    name = Path(compiler).name.lower()
    if name in ("cl", "cl.exe"):
        return [[compiler, "/nologo", "/O2", "/std:c++17", "/EHsc", str(SOURCE), f"/Fe:{exe}", f"/Fo:{BUILD_DIR}{os.sep}"]]
    plain = [compiler, "-O2", "-std=c++17", "-pthread", str(SOURCE), "-o", str(exe)]
    if os.name == "nt" and "g++" in name:
        # MinGW: link the runtime in, so the program does not depend on DLLs being on PATH
        return [plain[:4] + ["-static"] + plain[4:], plain]
    return [plain]


def build_info() -> dict | None:
    if BUILD_INFO.exists() and EXE.exists():
        try:
            return json.loads(BUILD_INFO.read_text())
        except json.JSONDecodeError:
            return None
    return None


def is_current() -> bool:
    info = build_info()
    return bool(info) and info.get("source_sha256") == source_sha256()


def build(force: bool = False, verbose: bool = False) -> Path:
    """Compile the core if it is missing or older than its source."""
    if os.environ.get("BJLAB_NO_CORE"):
        raise CoreUnavailable("the compiled core is switched off (BJLAB_NO_CORE is set)")
    if not force and is_current():
        return EXE
    compilers = _candidates()
    if not compilers:
        raise CoreUnavailable(
            "No C++ compiler found on PATH (looked for g++, clang++, cl). "
            "Install one (see README, Windows quick start) or use --engine python."
        )
    BUILD_DIR.mkdir(exist_ok=True)
    errors = []
    for compiler in compilers:
        cmd = None
        for attempt in _compile_commands(compiler, EXE):
            if verbose:
                print("building core:", " ".join(attempt), file=sys.stderr)
            try:
                proc = subprocess.run(attempt, capture_output=True, text=True, cwd=str(ROOT))
            except OSError as exc:
                errors.append(f"{compiler}: {exc}")
                break
            if proc.returncode == 0 and EXE.exists():
                cmd = attempt
                break
            errors.append(f"{compiler}: {proc.stdout}\n{proc.stderr}")
        if cmd is None:
            continue
        try:
            ver = subprocess.run([compiler, "--version"], capture_output=True, text=True)
            version_text = (ver.stdout or ver.stderr).splitlines()[0] if (ver.stdout or ver.stderr) else compiler
        except OSError:
            version_text = compiler
        BUILD_INFO.write_text(
            json.dumps({"source_sha256": source_sha256(), "compiler": version_text, "command": cmd}, indent=2)
        )
        return EXE
    raise CoreUnavailable("Could not compile the core:\n" + "\n".join(errors))


def available() -> bool:
    try:
        build()
        return True
    except CoreUnavailable:
        return False


def _run(args: list[str], stdin: str | None = None) -> str:
    exe = build()
    proc = subprocess.run([str(exe)] + args, input=stdin, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"bjcore failed ({proc.returncode}): {proc.stderr.strip()}")
    return proc.stdout


def version() -> str:
    return _run(["version"]).strip()


def run_sim(
    cfg: SimConfig,
    sessions: int,
    seed: int,
    first: int = 0,
    threads: int = 0,
    n_paths: int = 0,
    keep: Path | None = None,
):
    """Run sessions in the core.

    Returns (records int32[n,16], paths int32[n_paths,target] or None, summary dict).
    `keep`, if given, is a directory where the raw record file is left for hashing.
    """
    cfg.validate()
    tmp = Path(tempfile.mkdtemp(prefix="bjlab_")) if keep is None else Path(keep)
    tmp.mkdir(parents=True, exist_ok=True)
    out = tmp / "sessions.i32"
    pout = tmp / "paths.i32"
    try:
        args = ["sim"] + cfg.core_args() + [
            f"sessions={sessions}", f"seed={seed}", f"first={first}", f"threads={threads}",
            f"n_paths={n_paths}", f"out={out}",
        ]
        if n_paths:
            args.append(f"paths_out={pout}")
        summary = json.loads(_run(args))
        recs = np.fromfile(out, dtype="<i4").reshape(-1, NFIELDS)
        paths = None
        if n_paths:
            paths = np.fromfile(pout, dtype="<i4").reshape(-1, cfg.target_wagers)
        return recs, paths, summary
    finally:
        if keep is None:
            shutil.rmtree(tmp, ignore_errors=True)


def run_refstream(runs: int = 8, trials: int = 62500, threads: int = 0):
    """Run the independent engine on the frozen program's random streams."""
    tmp = Path(tempfile.mkdtemp(prefix="bjlab_"))
    out = tmp / "ref.i32"
    try:
        summary = json.loads(_run(["refstream", f"runs={runs}", f"trials={trials}", f"threads={threads}", f"out={out}"]))
        recs = np.fromfile(out, dtype="<i4").reshape(runs, trials, NFIELDS)
        return recs, summary
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run_rounds(cfg: SimConfig, rounds):
    """Play prescribed rounds.  `rounds` is a list of (unit_caps, cards).

    Returns one dict per round, or {"error": ...} when the shoe ran out.
    """
    lines = [",".join(str(c) for c in caps) + ";" + " ".join(str(c) for c in cards) for caps, cards in rounds]
    text = _run(["rounds"] + cfg.core_args(), stdin="\n".join(lines) + "\n")
    results = []
    for line in text.splitlines():
        if line.startswith("ERR"):
            results.append({"error": line[4:]})
            continue
        head, *seat_parts = [p.strip() for p in line.split("|")]
        used, dnat, dplayed, dtotal, hole_pos = (int(x) for x in head.split())
        seats = []
        for part in seat_parts:
            toks = part.split()
            net, committed, natural, natural_win, blocked, nh = (int(x) for x in toks[:6])
            hands = [tuple(int(v) for v in t.split(":")) for t in toks[6:]]
            seats.append({
                "net": net, "committed": committed, "natural": bool(natural),
                "natural_win": bool(natural_win), "blocked": bool(blocked), "hands": hands,
            })
        results.append({
            "used": used, "dealer_natural": bool(dnat), "dealer_played": bool(dplayed),
            "dealer_total": dtotal, "hole_pos": hole_pos, "seats": seats,
        })
    return results


def dump_tables() -> dict:
    out = {"split": {}, "double": {}, "stand": {}, "hilo": {}}
    for line in _run(["tables"]).splitlines():
        kind, *nums = line.split()
        nums = [int(x) for x in nums]
        if kind == "split":
            out["split"][(nums[0], nums[1])] = bool(nums[2])
        elif kind in ("double", "stand"):
            out[kind][(nums[0], bool(nums[1]), nums[2])] = bool(nums[3])
        elif kind == "hilo":
            out["hilo"][nums[0]] = nums[1]
    return out


def rng_vector(initstate: int, initseq: int, n: int):
    return [tuple(int(x) for x in line.split()) for line in _run(["rng", str(initstate), str(initseq), str(n)]).splitlines()]
