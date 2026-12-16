"""One simulated week from a $1,000 balance at different flat stakes.  Pretend money, simulator only.

A "week" has to be assumed.  Here it is HOURS of watching a table at
ROUNDS_PER_HOUR rounds an hour; both are stated in the output and neither is a
measurement.  A session runs for that many rounds, or until less than one stake
is left.  Stakes are flat: the same amount on every selected round.

The engine counts in stake units, so each stake is simulated as a balance of
1000 / stake units and the results are converted back to dollars.

Run:  python studies/one_week.py                 (40 hours)
      python studies/one_week.py --hours 168     (round the clock)

Nothing here places a wager anywhere.  It is a simulation of assumed rules.
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bjlab.manifest import code_version, environment, now_utc, sha256_file, write_json  # noqa: E402
from bjlab.rules import REFERENCE  # noqa: E402
from bjlab.runner import run_condition  # noqa: E402
from bjlab.stress import _TYPICAL  # noqa: E402

BALANCE = 1000  # dollars
STAKES = (5, 10, 25, 50, 100)  # dollars, flat
ROUNDS_PER_HOUR = 60  # assumption
SEED = 20240229
NO_WAGER_LIMIT = 1_000_000  # the session is ended by time or by the balance, never by a wager count
CONDITIONS = (
    ("reference", "Reference model", REFERENCE),
    ("ordinary", "Ordinary table (assumed)", _TYPICAL),
    ("ordinary_6to5", "Ordinary table, naturals pay 6 to 5", replace(_TYPICAL, natural_payout_tenths=12)),
)


def run(hours: float, sessions: int, engine: str) -> dict:
    rounds = int(round(hours * ROUNDS_PER_HOUR))
    rows = []
    for key, label, base in CONDITIONS:
        for stake in STAKES:
            cfg = replace(base, start_balance_tenths=BALANCE * 10 // stake, target_wagers=NO_WAGER_LIMIT, max_observed=rounds)
            s = run_condition(f"week_{key}_{stake}", cfg, sessions, SEED, engine=engine, n_paths=0, save=False)["summary"]
            net = s["net"]
            rows.append({
                "condition": key, "label": label, "stake_dollars": stake, "start_balance_dollars": BALANCE, "stakes_in_balance": BALANCE // stake,
                "net_dollars": {k: stake * net[k] for k in ("mean", "lo", "hi", "sd", "p05", "p25", "p50", "p75", "p95", "min", "max")},
                "ahead": s["ahead"]["p"], "behind": s["behind"]["p"],
                "ran_out_of_money": s["incomplete"]["stopped_below_one_dollar"] / sessions,
                "wagers_placed_mean": s["scored_wagers"]["mean"], "rounds_watched_mean": s["observed_rounds"]["mean"],
                "net_per_wager_in_stakes": s["return_per_initial_wager"]["ratio"],
                "config": cfg.to_dict(),
            })
    return {
        "created_utc": now_utc(),
        "note": "Simulated with pretend money under assumed rules. Nothing here measures a real table.",
        "assumptions": {"hours": hours, "rounds_per_hour": ROUNDS_PER_HOUR, "rounds_watched": rounds, "start_balance_dollars": BALANCE,
                        "stake": "flat: the same amount on every selected round"},
        "sessions_per_row": sessions, "seed": SEED, "rows": rows,
        "script_sha256": sha256_file(Path(__file__)), "code_version": code_version(), "environment": environment(),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="One simulated week from $1,000 at several flat stakes (pretend money).")
    ap.add_argument("--hours", type=float, default=40.0)
    ap.add_argument("--sessions", type=int, default=100_000)
    ap.add_argument("--engine", choices=("auto", "core", "python"), default="auto")
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)
    out = Path(args.out) if args.out else ROOT / "results" / f"one_week_{int(round(args.hours))}h.json"
    res = run(args.hours, args.sessions, args.engine)
    write_json(out, res)
    a = res["assumptions"]
    print(f"One simulated week: {a['hours']:g} hours at an assumed {a['rounds_per_hour']} rounds an hour = {a['rounds_watched']:,} rounds watched, "
          f"from ${BALANCE:,}, {args.sessions:,} simulated weeks per row, pretend money\n")
    print(f"{'condition':<37}{'stake':>6}  {'average net [95% interval]':<34}{'middle':>9}{'worst 5%':>10}{'best 5%':>10}{'behind':>8}{'broke':>7}{'wagers':>8}")
    for r in res["rows"]:
        n = r["net_dollars"]
        print(f"{r['label']:<37}{'$' + str(r['stake_dollars']):>6}  {n['mean']:+9.2f} [{n['lo']:+8.2f}, {n['hi']:+8.2f}]   "
              f"{n['p50']:+9.0f}{n['p05']:+10.0f}{n['p95']:+10.0f}{100 * r['behind']:7.1f}%{100 * r['ran_out_of_money']:6.1f}%{r['wagers_placed_mean']:8.0f}")
    print(f"\nsaved {out.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
