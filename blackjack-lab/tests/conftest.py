"""Shared test helpers.

Three implementations are exercised:
  python  - bjlab.engine (the readable specification)
  core    - core/bjcore.cpp (the fast independent implementation)
  frozen  - reference/equal.cpp, unmodified, via tests/oracle/frozen_oracle.cpp

Tests that need a compiler skip cleanly when none is installed.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bjlab import core  # noqa: E402
from bjlab.engine import FixedShoe, ShoeExhausted, play_round  # noqa: E402
from bjlab.rules import REFERENCE, SimConfig  # noqa: E402

ORACLE_SRC = ROOT / "tests" / "oracle" / "frozen_oracle.cpp"
ORACLE_EXE = ROOT / "build" / ("frozen_oracle.exe" if os.name == "nt" else "frozen_oracle")


def pytest_configure(config):
    config.addinivalue_line("markers", "full: long-running checks (full 500,000-session reproduction)")


def _build_oracle() -> Path | None:
    if os.environ.get("BJLAB_NO_CORE"):
        return None
    newest_src = max(ORACLE_SRC.stat().st_mtime, (ROOT / "reference" / "equal.cpp").stat().st_mtime)
    if ORACLE_EXE.exists() and ORACLE_EXE.stat().st_mtime >= newest_src:
        return ORACLE_EXE
    ORACLE_EXE.parent.mkdir(exist_ok=True)
    for compiler in core._candidates():
        name = Path(compiler).name.lower()
        if name in ("cl", "cl.exe"):
            cmd = [compiler, "/nologo", "/O1", "/std:c++17", "/EHsc", f"/I{ROOT / 'reference'}", str(ORACLE_SRC),
                   f"/Fe:{ORACLE_EXE}", f"/Fo:{ORACLE_EXE.parent}{os.sep}"]
        else:
            cmd = [compiler, "-O1", "-std=c++17", "-w", "-I", str(ROOT / "reference"), str(ORACLE_SRC), "-o", str(ORACLE_EXE)]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True)
        except OSError:
            continue
        if proc.returncode == 0 and ORACLE_EXE.exists():
            return ORACLE_EXE
    return None


@pytest.fixture(scope="session")
def core_ok():
    if not core.available():
        pytest.skip("no C++ compiler available: compiled core not built")
    return True


@pytest.fixture(scope="session")
def oracle_exe():
    exe = _build_oracle()
    if exe is None:
        pytest.skip("no C++ compiler available: frozen-source oracle not built")
    return exe


def frozen_rounds(exe: Path, card_lists):
    """Feed prescribed card sequences to the frozen Game.  One dict per round."""
    text = "\n".join(" ".join(str(c) for c in cards) for cards in card_lists) + "\n"
    proc = subprocess.run([str(exe), "rounds"], input=text, capture_output=True, text=True, check=True)
    out = []
    for line in proc.stdout.splitlines():
        if line.startswith("ERR"):
            out.append({"error": line[4:]})
            continue
        toks = line.split()
        used, net, cost, natural, nh = (int(x) for x in toks[:5])
        hands = [tuple(int(v) for v in t.split(":")) for t in toks[5:]]
        out.append({"used": used, "net": net, "committed": cost, "natural_win": bool(natural), "hands": hands})
    return out


def frozen_tables(exe: Path) -> dict:
    proc = subprocess.run([str(exe), "tables"], capture_output=True, text=True, check=True)
    out = {"split": {}, "double": {}, "stand": {}}
    for line in proc.stdout.splitlines():
        kind, *nums = line.split()
        nums = [int(x) for x in nums]
        if kind == "split":
            out["split"][(nums[0], nums[1])] = bool(nums[2])
        else:
            out[kind][(nums[0], bool(nums[1]), nums[2])] = bool(nums[3])
    return out


def python_round(cards, caps=(8,), cfg: SimConfig = REFERENCE) -> dict:
    """One prescribed round in the Python engine, in the same shape core.run_rounds returns."""
    shoe = FixedShoe(cards)
    try:
        rr = play_round(shoe, cfg, list(caps))
    except ShoeExhausted:
        return {"error": "exhausted"}
    return {
        "used": rr.end_pos,
        "dealer_natural": rr.dealer_natural,
        "dealer_played": rr.dealer_played,
        "dealer_total": rr.dealer_total,
        "hole_pos": rr.hole_pos,
        "seats": [
            {
                "net": s.net, "committed": s.committed, "natural": s.natural, "natural_win": s.natural_win,
                "blocked": s.blocked, "hands": [(h.total, h.stake) for h in s.hands],
            }
            for s in rr.seats
        ],
    }


class Engines:
    """Run a prescribed round through one named engine."""

    def __init__(self, name: str):
        self.name = name

    def round(self, cards, caps=(8,), cfg: SimConfig = REFERENCE) -> dict:
        if self.name == "python":
            return python_round(cards, caps, cfg)
        return core.run_rounds(cfg, [(caps, cards)])[0]


@pytest.fixture(params=["python", "core"])
def engine(request):
    if request.param == "core" and not core.available():
        pytest.skip("no C++ compiler available")
    return Engines(request.param)
