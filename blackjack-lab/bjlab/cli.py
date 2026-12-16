"""Command line interface:  python -m bjlab <command>

  build        compile the C++ core
  test         run the automated tests (fast by default, --full for everything)
  reproduce    Phase 1: reproduce the frozen experiment (--fast or --full)
  simulate     run one condition
  stress       Phase 3: stress-test the assumptions (--fast or --full)
  synth        write a labelled synthetic recording (event CSV)
  replay       Phase 2: replay a completed recording
  holdout      Phase 5: investigation on unseen data
  dashboard    Phase 4: build the local HTML dashboard
  report       rebuild REPORT.md from the saved results
  all          reproduce + stress + holdout + dashboard + report

Everything is offline and uses pretend money.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results"


def _pct(w: dict) -> str:
    return f"{100 * w['p']:.2f}%"


def cmd_build(args) -> int:
    from . import core

    exe = core.build(force=args.force, verbose=True)
    print(f"core ready: {exe}  ({core.version()})")
    print(json.dumps(core.build_info(), indent=1))
    return 0


def cmd_test(args) -> int:
    """Run pytest and keep a small record of what actually ran (results/tests_<mode>.json)."""
    import time
    import xml.etree.ElementTree as ET

    from .manifest import code_version, environment, now_utc, write_json

    mode = "full" if args.full else "fast"
    junit = ROOT / "build" / f"pytest_{mode}.xml"
    junit.parent.mkdir(parents=True, exist_ok=True)
    if junit.exists():
        junit.unlink()
    cmd = [sys.executable, "-m", "pytest", "-q", str(ROOT / "tests"), f"--junitxml={junit}"]
    if not args.full:
        cmd += ["-m", "not full"]
    t0 = time.time()
    rc = subprocess.call(cmd, cwd=str(ROOT))
    record = {"mode": mode, "created_utc": now_utc(), "exit_code": rc, "seconds": round(time.time() - t0, 1),
              "command": "python -m bjlab test" + (" --full" if args.full else ""),
              "code_version": code_version(), "environment": environment()}
    try:
        root = ET.parse(junit).getroot()
        suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
        total = sum(int(s.get("tests", 0)) for s in suites)
        failed = sum(int(s.get("failures", 0)) + int(s.get("errors", 0)) for s in suites)
        skipped = sum(int(s.get("skipped", 0)) for s in suites)
        files = {}
        for case in root.iter("testcase"):
            name = (case.get("classname") or "").split(".")[-1]
            entry = files.setdefault(name, {"passed": 0, "failed": 0, "skipped": 0})
            if case.find("failure") is not None or case.find("error") is not None:
                entry["failed"] += 1
            elif case.find("skipped") is not None:
                entry["skipped"] += 1
            else:
                entry["passed"] += 1
        record.update({"tests": total, "passed": total - failed - skipped, "failed": failed, "skipped": skipped, "by_file": files})
    except (OSError, ET.ParseError) as exc:
        record["note"] = f"test counts unavailable: {exc}"
    write_json(RESULTS / f"tests_{mode}.json", record)
    return rc


def print_reproduction(res: dict) -> None:
    a = res["A_frozen_output_vs_brief"]
    print("\nA. Frozen program output vs the table in the brief")
    print(f"   frozen source unmodified (SHA-256 matches): {a['frozen_source_unmodified']}")
    for m in a["models"]:
        f = m["frozen_output"]
        print(f"   model {m['model']}: mean ${f['mean']:.4f}  ahead {f['ahead']:.2f}%  behind {f['behind']:.2f}%  <=$90 {f['low']:.2f}%"
              f"   matches brief: {m['matches_to_printed_precision']}")
    print(f"   observed rounds per session: {a['observed_rounds_mean']:.6f}   matches brief: {a['observed_matches_brief']}")
    a2 = res["A2_frozen_program_rerun"]
    print(f"   frozen program re-run on this machine: {a2['status']}" + (f" ({a2.get('reason') or a2.get('note') or a2.get('command')})" if a2.get('reason') or a2.get('note') or a2.get('command') else ""))

    b = res["B_shared_cards"]
    print("\nB. Independent engine on the frozen program's card streams (shared cards)")
    if b["status"] == "unverified":
        print(f"   UNVERIFIED: {b['reason']}")
    else:
        print(f"   {b['rows_identical']} of {b['rows_compared']} output rows identical "
              f"({b['sessions']:,} sessions, {b['rounds_dealt']:,} rounds)  ->  {b['status'].upper()}")
        print(f"   sessions touching a bankroll limit: {b['sessions_touching_a_bankroll_limit']}")

    c = res["C_independent_randomness"]
    print(f"\nC. Independent engine, independent random numbers ({c['sessions']:,} sessions, seed {c['seed']}, engine {c['engine']})")
    print(f"   {'model':<50} {'mean bal':>9} {'95% CI':>21} {'frozen':>9} {'z':>6}  {'ahead':>7} {'behind':>7} {'<=$90':>7}")
    for m in c["models"]:
        mine = m["mine"]
        p = m["proportions"]
        print(f"   {m['name']:<50} {mine['mean']:>9.4f} [{mine['lo']:>8.4f}, {mine['hi']:>8.4f}] {m['frozen_mean']:>9.4f} {m['difference']['z']:>6.2f}"
              f"  {_pct(p['ahead']['mine']):>7} {_pct(p['behind']['mine']):>7} {_pct(p['low']['mine']):>7}")
    o = c["observed_rounds"]
    print(f"   observed rounds per session: {o['mine']['mean']:.3f} (frozen {o['frozen']:.3f}, z {o['z']:.2f})")
    print(f"   largest |z| over {c['comparisons']} comparisons: {c['largest_abs_z']:.2f}  ->  "
          f"{'consistent' if c['consistent_at_3_sigma'] else 'INCONSISTENT'} with the frozen benchmark")
    pr = c["paired"]
    for key, label in (("selected_minus_shuffled_control", "selected - shuffled control"),
                       ("selected_minus_first_100_rounds", "selected - first 100 rounds"),
                       ("cost_of_six_to_five", "3:2 - 6:5 on the same rounds")):
        d = pr[key]
        print(f"   paired {label:<30} ${d['mean']:+.4f}  [{d['lo']:+.4f}, {d['hi']:+.4f}]")


def cmd_reproduce(args) -> int:
    from .manifest import write_json
    from .reproduce import reproduce

    res = reproduce(args.full, seed=args.seed, engine=args.engine, sessions=args.sessions, rerun_frozen=args.rerun_frozen)
    out = RESULTS / f"reproduction_{res['mode']}.json"
    write_json(out, res)
    print_reproduction(res)
    print(f"\nsaved {out.relative_to(ROOT)}")
    b = res["B_shared_cards"]["status"]
    ok = res["A_frozen_output_vs_brief"]["all_match"] and b in ("identical", "unverified") and res["C_independent_randomness"]["consistent_at_3_sigma"]
    return 0 if ok else 1


def _parse_overrides(pairs) -> dict:
    from dataclasses import fields

    from .rules import SimConfig

    types = {f.name: f.type for f in fields(SimConfig)}
    out = {}
    for pair in pairs or []:
        if "=" not in pair:
            raise SystemExit(f"expected key=value, got {pair!r}")
        key, value = pair.split("=", 1)
        if key not in types:
            raise SystemExit(f"unknown setting {key!r}; valid: {', '.join(sorted(types))}")
        t = str(types[key])
        if "bool" in t:
            out[key] = value.lower() in ("1", "true", "yes", "on")
        elif "int" in t:
            out[key] = int(value)
        else:
            out[key] = value
    return out


def print_summary(name: str, s: dict) -> None:
    net = s["net"]
    print(f"\n{name}: {s['sessions']:,} sessions")
    print(f"  average net        ${net['mean']:+.4f}   95% CI [{net['lo']:+.4f}, {net['hi']:+.4f}]   median ${net['median']:+.2f}   5th pct ${s['net_p05']:+.2f}")
    print(f"  ahead / tied / behind   {_pct(s['ahead'])} / {_pct(s['tied'])} / {_pct(s['behind'])}")
    o = s["observed_rounds"]
    print(f"  rounds observed    mean {o['mean']:.1f}   median {o['median']:.0f}   95th pct {o['p95']:.0f}   wagers scored mean {s['scored_wagers']['mean']:.2f}")
    r1, r2 = s["return_per_initial_wager"], s["return_per_dollar_committed"]
    if r1["ratio"] is not None:
        print(f"  return per initial wager {100 * r1['ratio']:+.3f}% [{100 * r1['lo']:+.3f}, {100 * r1['hi']:+.3f}]   per dollar committed {100 * r2['ratio']:+.3f}%")
        print(f"  net per 100 scored wagers ${s['net_per_100_scored_wagers']['ratio']:+.3f}   net per 100 observed rounds ${s['net_per_100_observed_rounds']['ratio']:+.4f}")
    dd = s["max_drawdown"]
    print(f"  max drawdown       median ${dd['median']:.1f}   95th pct ${dd['p95']:.1f}   money wagered mean ${s['money_wagered']['mean']:.2f}")
    inc = s["incomplete"]
    print(f"  incomplete sessions {_pct(inc['sessions'])}   never bet {_pct(inc['never_bet'])}   bankroll-affected {s['bankroll_affected']['action_refused_sessions']}")
    fw = s["fixed_window"]["selected"]
    print(f"  first {s['fixed_window']['observed_rounds']} observed rounds: {fw['wagers']['mean']:.2f} wagers, net ${fw['net']['mean']:+.4f}, no bet in {_pct(fw['sessions_with_no_bet'])} of sessions")


def cmd_simulate(args) -> int:
    from .rules import REFERENCE, SimConfig
    from .runner import run_condition

    if args.config:
        cfg = SimConfig.from_dict(json.loads(Path(args.config).read_text()))
    else:
        cfg = REFERENCE
    cfg = replace(cfg, **_parse_overrides(args.set))
    cfg.validate()
    run = run_condition(args.name, cfg, args.sessions, args.seed, engine=args.engine)
    print_summary(args.name, run["summary"])
    print(f"\nrecords + manifest saved under runs/{args.name}/  (data sha256 {run['manifest']['data']['records_sha256'][:16]}...)")
    return 0


def cmd_stress(args) -> int:
    from .stress import print_stress, run_stress

    res = run_stress(full=args.full, seed=args.seed, engine=args.engine, sessions=args.sessions)
    from .manifest import write_json

    out = RESULTS / f"stress_{res['mode']}.json"
    write_json(out, res)
    print_stress(res)
    print(f"\nsaved {out.relative_to(ROOT)}")
    return 0


def cmd_synth(args) -> int:
    from .replay.synth import PROFILES, write_synthetic_csv

    info = write_synthetic_csv(Path(args.out), profile=args.profile, tables=args.tables, shoes=args.shoes, seed=args.seed)
    print(json.dumps(info, indent=1))
    print(f"profiles: {', '.join(PROFILES)}")
    return 0


def cmd_replay(args) -> int:
    from .replay.report import print_replay, run_replay_command

    res = run_replay_command(args)
    print_replay(res)
    return 0 if not res.get("fatal") else 1


def cmd_holdout(args) -> int:
    from .holdout import print_holdout, run_holdout
    from .manifest import write_json

    res = run_holdout(full=args.full, seed=args.seed, engine=args.engine, recordings=getattr(args, "recording", None),
                      unlock=getattr(args, "unlock_holdout", False), workers=getattr(args, "workers", None))
    out = RESULTS / f"holdout_{res['mode']}.json"
    write_json(out, res)
    print_holdout(res)
    print(f"\nsaved {out.relative_to(ROOT)}")
    return 0


def cmd_dashboard(args) -> int:
    from .dashboard import build_dashboard

    out = build_dashboard(Path(args.out) if args.out else ROOT / "dashboard.html")
    print(f"dashboard written: {out}")
    print("open it in any browser; it is a single self-contained file and needs no network")
    return 0


def cmd_report(args) -> int:
    from .report import build_report

    out = build_report(Path(args.out) if args.out else ROOT / "REPORT.md")
    print(f"report written: {out}")
    return 0


def cmd_all(args) -> int:
    rc = 0
    for name, fn in (("reproduce", cmd_reproduce), ("stress", cmd_stress), ("holdout", cmd_holdout)):
        print(f"\n===== {name} =====")
        rc |= fn(args)
    args.out = None
    rc |= cmd_dashboard(args)
    rc |= cmd_report(args)
    return rc


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="bjlab", description="Offline blackjack experiment (pretend money only).")
    sub = p.add_subparsers(dest="command", required=True)

    def add_common(sp, with_mode=True):
        if with_mode:
            g = sp.add_mutually_exclusive_group()
            g.add_argument("--fast", dest="full", action="store_false", help="quick run (default)")
            g.add_argument("--full", dest="full", action="store_true", help="full-size run")
            sp.set_defaults(full=False)
        sp.add_argument("--seed", type=int, default=20240229)
        sp.add_argument("--engine", choices=("auto", "core", "python"), default="auto")
        sp.add_argument("--sessions", type=int, default=None, help="override the number of sessions")

    sp = sub.add_parser("build", help="compile the C++ core")
    sp.add_argument("--force", action="store_true")
    sp.set_defaults(fn=cmd_build)

    sp = sub.add_parser("test", help="run the automated tests")
    sp.add_argument("--full", action="store_true")
    sp.set_defaults(fn=cmd_test)

    sp = sub.add_parser("reproduce", help="Phase 1: reproduce the frozen experiment")
    add_common(sp)
    sp.add_argument("--rerun-frozen", action="store_true", help="also compile and run reference/equal.cpp here")
    sp.set_defaults(fn=cmd_reproduce)

    sp = sub.add_parser("simulate", help="run one condition")
    sp.add_argument("--name", default="custom")
    sp.add_argument("--config", help="JSON file with SimConfig fields")
    sp.add_argument("--set", nargs="*", metavar="key=value", help="override settings, e.g. cut=156 max_observed=3000")
    sp.add_argument("--sessions", type=int, default=20000)
    sp.add_argument("--seed", type=int, default=20240229)
    sp.add_argument("--engine", choices=("auto", "core", "python"), default="auto")
    sp.set_defaults(fn=cmd_simulate)

    sp = sub.add_parser("stress", help="Phase 3: stress-test the assumptions")
    add_common(sp)
    sp.set_defaults(fn=cmd_stress)

    sp = sub.add_parser("synth", help="write a labelled synthetic recording")
    sp.add_argument("--out", default=str(ROOT / "data" / "sample_events.csv"))
    sp.add_argument("--profile", default="table_3seats")
    sp.add_argument("--tables", type=int, default=2)
    sp.add_argument("--shoes", type=int, default=3, help="shoes per table")
    sp.add_argument("--seed", type=int, default=7)
    sp.set_defaults(fn=cmd_synth)

    sp = sub.add_parser("replay", help="Phase 2: replay a completed recording")
    sp.add_argument("csv", help="event CSV (see docs/EVENT_SCHEMA.md)")
    sp.add_argument("--seat", default="1", help="recorded seat to score (default 1)")
    sp.add_argument("--rules", default=None, help="JSON file of verified rule sets (default data/rule_sets.json)")
    sp.add_argument("--holdout-fraction", type=float, default=0.5, help="share of later shoes reserved (default 0.5)")
    sp.add_argument("--unlock-holdout", action="store_true", help="evaluate the reserved shoes (logged)")
    sp.add_argument("--estimator", choices=("pool", "naive"), default="pool")
    sp.add_argument("--gap-policy", choices=("skip", "pool"), default="skip")
    sp.add_argument("--out", default=None, help="output directory (default runs/replay_<file stem>)")
    sp.add_argument("--audit", type=int, default=0, metavar="N", help="print an audit trail for the first N selected rounds")
    sp.add_argument("--bootstrap", type=int, default=2000)
    sp.add_argument("--seed", type=int, default=12345)
    sp.set_defaults(fn=cmd_replay)

    sp = sub.add_parser("holdout", help="Phase 5: investigation on unseen data")
    add_common(sp)
    sp.add_argument("--recording", action="append", metavar="CSV", help="a real event CSV to include (repeatable)")
    sp.add_argument("--unlock-holdout", action="store_true", help="open the reserved shoes of the supplied recordings (logged)")
    sp.add_argument("--workers", type=int, default=None, help="worker processes for the synthetic recordings")
    sp.set_defaults(fn=cmd_holdout)

    sp = sub.add_parser("dashboard", help="Phase 4: build the local HTML dashboard")
    sp.add_argument("--out", default=None)
    sp.set_defaults(fn=cmd_dashboard)

    sp = sub.add_parser("report", help="rebuild REPORT.md from saved results")
    sp.add_argument("--out", default=None)
    sp.set_defaults(fn=cmd_report)

    sp = sub.add_parser("all", help="reproduce + stress + holdout + dashboard + report")
    add_common(sp)
    sp.add_argument("--rerun-frozen", action="store_true")
    sp.set_defaults(fn=cmd_all)

    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
