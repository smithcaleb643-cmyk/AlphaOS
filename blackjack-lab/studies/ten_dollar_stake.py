"""What changes when the flat stake is $10 instead of $1?  Pretend money, simulator only.

The engine counts in stake units, so a $10 stake from a $100 balance is exactly
a $1 stake from a $10 balance with every dollar figure multiplied by ten.  Two
starting balances are compared:

  $1,000   100 stakes, the same proportions as the brief's reference model
  $100     10 stakes: the brief's starting balance with the stake raised tenfold

The bankroll rules are the brief's: a session stops when less than one stake is
left, a split or double the balance cannot cover is not made, and a session
ends after 100 scored wagers or 3,000 rounds watched.

Run:  python studies/ten_dollar_stake.py

Nothing here places a wager anywhere.  It is a simulation.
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

STAKE = 10  # dollars per stake unit
SEED = 20240229
CONDITIONS = (
    ("reference", "Reference model", replace(REFERENCE, max_observed=3000)),
    ("ordinary", "Ordinary table (assumed)", _TYPICAL),
    ("ordinary_6to5", "Ordinary table, naturals pay 6 to 5", replace(_TYPICAL, natural_payout_tenths=12)),
)
BALANCES = (1000, 100)  # dollars


def _dollars(d: dict, keys) -> dict:
    return {k: (None if d.get(k) is None else STAKE * d[k]) for k in keys}


def run(sessions: int, engine: str) -> dict:
    rows = []
    for key, label, base in CONDITIONS:
        for balance in BALANCES:
            cfg = replace(base, start_balance_tenths=balance * 10 // STAKE)  # balance in stake units, in tenths
            s = run_condition(f"stake10_{key}_{balance}", cfg, sessions, SEED, engine=engine, n_paths=0, save=False)["summary"]
            inc = s["incomplete"]
            rows.append({
                "condition": key, "label": label, "stake_dollars": STAKE, "start_balance_dollars": balance, "stakes_in_balance": balance // STAKE,
                "sessions": sessions, "seed": SEED,
                "net_dollars": _dollars(s["net"], ("mean", "lo", "hi", "sd", "p05", "p25", "p50", "p75", "p95", "min", "max")),
                "ahead": s["ahead"]["p"], "behind": s["behind"]["p"], "level": s["tied"]["p"],
                "ran_out_of_money": inc["stopped_below_one_dollar"] / sessions,
                "never_bet": inc["never_bet"]["p"],
                "hit_observation_limit": inc["hit_observation_limit"] / sessions,
                "sessions_with_a_split_or_double_refused": s["bankroll_affected"]["action_refused_sessions"] / sessions,
                "wagers_placed_mean": s["scored_wagers"]["mean"],
                "rounds_watched_mean": s["observed_rounds"]["mean"],
                "largest_drop_dollars": _dollars(s["max_drawdown"], ("p50", "p95")),
                "config": cfg.to_dict(),
            })
    return {
        "created_utc": now_utc(),
        "note": "Simulated with pretend money. A $10 flat stake on selected rounds; nothing here measures a real table.",
        "stake_dollars": STAKE, "sessions_per_row": sessions, "seed": SEED, "rows": rows,
        "script_sha256": sha256_file(Path(__file__)), "code_version": code_version(), "environment": environment(),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Simulated $10 flat stake (pretend money).")
    ap.add_argument("--sessions", type=int, default=200_000)
    ap.add_argument("--engine", choices=("auto", "core", "python"), default="auto")
    ap.add_argument("--out", default=str(ROOT / "results" / "ten_dollar_stake.json"))
    args = ap.parse_args(argv)
    res = run(args.sessions, args.engine)
    write_json(Path(args.out), res)
    print(f"${STAKE} flat stake on selected rounds, {args.sessions:,} simulated sessions per row, pretend money\n")
    print(f"{'condition':<38}{'start':>7}  {'average net [95% interval]':<31}{'ahead':>7}{'behind':>8}{'broke':>8}{'wagers':>8}  {'middle session':>14}  {'worst 5%':>9}")
    for r in res["rows"]:
        n = r["net_dollars"]
        print(f"{r['label']:<38}{'$' + format(r['start_balance_dollars'], ','):>7}  "
              f"{n['mean']:+8.2f} [{n['lo']:+7.2f}, {n['hi']:+7.2f}]   {100 * r['ahead']:6.1f}%{100 * r['behind']:7.1f}%{100 * r['ran_out_of_money']:7.1f}%"
              f"{r['wagers_placed_mean']:8.1f}  {n['p50']:+14.2f}  {n['p05']:+9.2f}")
    print(f"\nsaved {Path(args.out).name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
