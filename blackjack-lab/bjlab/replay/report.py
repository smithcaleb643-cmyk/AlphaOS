"""Run a replay and analyse it: coverage, exclusions, outcomes and prediction quality.

Uncertainty comes from resampling whole shoes.  A shoe carries every strategy's
results with it, so paired comparisons stay paired, and repeated views of one
shoe have already been removed by the importer.
"""
from __future__ import annotations

import csv
import json
import math
from collections import Counter
from pathlib import Path

import numpy as np

from ..manifest import code_version, environment, now_utc, sha256_file, write_json
from ..rules import UNIT, strategy_fingerprint
from ..stats import wilson
from .engine import TableReplay
from .importer import ImportResult, plan_holdout, read_events

ROOT = Path(__file__).resolve().parent.parent.parent
FRESH_SHOE_P_HIGH = 5 / 13
MIN_SHOES_FOR_INTERVAL = 10  # below this no interval is reported at all

DECISION_COLUMNS = [
    "source_id", "table_id", "shoe_id", "round_id", "event_index", "timestamp", "split", "boundary",
    "cards_seen", "cards_unseen_known", "running_count", "remaining_estimate", "true_count", "p_high_model",
    "selected", "reason",
]
ROUND_COLUMNS = DECISION_COLUMNS + [
    "first_exposed_rank", "first_exposed_high", "wager", "rule_set", "seat_status", "seat_reason", "seat_detail",
    "net_tenths", "committed", "natural_win",
]


def load_rule_sets(path: Path | None) -> dict:
    path = Path(path) if path else ROOT / "data" / "rule_sets.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    return {k: v for k, v in data.items() if not k.startswith("_")}


def replay_streams(
    imp: ImportResult, *, seat: str = "1", rule_sets: dict, estimator: str = "pool", gap_policy: str = "skip",
    holdout_fraction: float = 0.5, unlock_holdout: bool = False, audit_rounds: int = 0, on_decision=None,
) -> dict:
    plan = plan_holdout(imp, holdout_fraction)
    raw = {
        "plan": plan, "decisions": [], "rounds": [], "exclusions": [], "shoes": {}, "audit": [],
        "sealed_shoes": 0, "sealed_rounds": 0, "events": 0, "tables": 0, "unknown_seconds": 0.0,
    }
    for (source_id, table_id), events in sorted(imp.streams.items()):
        tr = TableReplay(
            source_id, table_id, seat=seat, rule_sets=rule_sets, estimator=estimator, gap_policy=gap_policy,
            holdout=plan["holdout"], repeated_views=imp.repeated_views, unlock_holdout=unlock_holdout,
            audit_rounds=max(0, audit_rounds - len(raw["audit"])), on_decision=on_decision,
        )
        for ev in events:
            tr.feed(ev)
        tr.finish()
        raw["tables"] += 1
        raw["decisions"] += tr.decisions
        raw["rounds"] += tr.rounds
        raw["exclusions"] += tr.exclusions
        raw["shoes"].update(tr.shoes)
        raw["audit"] += tr.audit
        raw["sealed_shoes"] += tr.sealed_shoes
        raw["sealed_rounds"] += tr.sealed_rounds
        raw["events"] += tr.events_seen
        if tr.unknown_time[0] is not None:
            raw["unknown_seconds"] += tr.unknown_time[1] - tr.unknown_time[0]
    return raw


# --------------------------------------------------------------- analysis

_STAT_KEYS = (
    "n_sel", "net_sel", "com_sel", "n_non", "net_non", "n_base", "net_base",
    "k_sel", "m_sel", "k_non", "m_non", "b_model", "b_const", "m_all",
)


def _ratio(a, b):
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(b > 0, a / np.where(b > 0, b, 1), np.nan)


def _derived(s: dict) -> dict:
    """Statistics as functions of summed per-shoe totals (works on scalars or bootstrap vectors)."""
    ev_sel = _ratio(s["net_sel"], s["n_sel"])
    ev_non = _ratio(s["net_non"], s["n_non"])
    p_sel = _ratio(s["k_sel"], s["m_sel"])
    p_non = _ratio(s["k_non"], s["m_non"])
    return {
        "net_per_wager_selected": ev_sel,
        "net_per_wager_not_selected": ev_non,
        "net_per_wager_every_round": _ratio(s["net_base"], s["n_base"]),
        "selected_minus_not_selected": ev_sel - ev_non,
        "net_per_dollar_committed_selected": _ratio(s["net_sel"], s["com_sel"]),
        "first_card_high_selected": p_sel,
        "first_card_high_not_selected": p_non,
        "first_card_high_selected_minus_not_selected": p_sel - p_non,
        "first_card_high_selected_minus_fresh_deck": p_sel - FRESH_SHOE_P_HIGH,
        "brier_model_minus_constant": _ratio(s["b_model"], s["m_all"]) - _ratio(s["b_const"], s["m_all"]),
    }


def _bootstrap(per_shoe: np.ndarray, n_boot: int, seed: int) -> dict:
    n = per_shoe.shape[0]
    point = {k: float(v) for k, v in _derived({key: per_shoe[:, i].sum() for i, key in enumerate(_STAT_KEYS)}).items()}
    out = {k: {"point": (None if math.isnan(v) else v), "lo": None, "hi": None} for k, v in point.items()}
    if n < MIN_SHOES_FOR_INTERVAL or n_boot <= 0:
        return out  # too few independent shoes: a resampled interval would be meaningless
    rng = np.random.default_rng(seed)
    draws = {k: [] for k in point}
    done = 0
    while done < n_boot:
        b = min(200, n_boot - done)
        weights = rng.multinomial(n, np.full(n, 1.0 / n), size=b).astype(np.float64)
        sums = weights @ per_shoe
        d = _derived({key: sums[:, i] for i, key in enumerate(_STAT_KEYS)})
        for k in draws:
            draws[k].append(d[k])
        done += b
    for k in draws:
        v = np.concatenate(draws[k])
        v = v[~np.isnan(v)]
        if v.size >= max(50, n_boot // 2):
            lo, hi = np.quantile(v, [0.025, 0.975])
            out[k]["lo"], out[k]["hi"] = float(lo), float(hi)
            out[k]["usable_resamples"] = int(v.size)
    return out


def _bankroll(scored: list, start_tenths: int = 1000) -> dict:
    """Pretend-money balance over the scored wagers in chronological order."""
    ordered = sorted(scored, key=lambda r: (r["ts"] if r["ts"] is not None else 0.0, r["source_id"], r["table_id"], r["event_index"]))
    bal = peak = start_tenths
    max_dd = 0
    path, used, skipped_short, stopped = [], [], 0, False
    for r in ordered:
        if bal < UNIT:
            stopped = True
            break
        if r["committed"] * UNIT > bal:
            skipped_short += 1  # the balance could not have covered the recorded stakes
            continue
        bal += r["net_tenths"]
        peak = max(peak, bal)
        max_dd = max(max_dd, peak - bal)
        path.append(bal / 10.0)
        used.append(r)
    blocks = [sum(r["net_tenths"] for r in used[i:i + 100]) / 10.0 for i in range(0, len(used) - 99, 100)]
    return {
        "start": start_tenths / 10.0, "wagers": len(used), "final_balance": bal / 10.0,
        "net": (bal - start_tenths) / 10.0, "max_drawdown": max_dd / 10.0,
        "money_wagered": float(sum(r["committed"] for r in used)),
        "stopped_below_one_dollar": stopped, "rounds_balance_could_not_cover": skipped_short,
        "path": path if len(path) <= 4000 else [path[i] for i in np.linspace(0, len(path) - 1, 4000).astype(int)],
        "blocks_of_100_wagers": {
            "complete_blocks": len(blocks),
            "mean_net": float(np.mean(blocks)) if blocks else None,
            "ahead": int(sum(b > 0 for b in blocks)), "tied": int(sum(b == 0 for b in blocks)), "behind": int(sum(b < 0 for b in blocks)),
        },
    }


_CAL_EDGES = [0.0, 0.355, 0.37, 0.385, 0.40, 0.415, 0.43, 1.0]


def shoe_matrix(raw: dict, split: str):
    """Per-shoe totals for one split: (matrix [shoes x _STAT_KEYS], calibration bins, unknown-outcome reasons).

    Only rounds with a confirmed shoe boundary count.  One row per shoe, so the
    matrices of several independent recordings can be stacked and resampled.
    """
    confirmed = [r for r in raw["rounds"] if r["split"] == split and r["boundary"] == "confirmed"]
    shoes = {k: v for k, v in raw["shoes"].items() if v["split"] == split}
    index = {k: i for i, k in enumerate(sorted(shoes))}
    per_shoe = np.zeros((len(index), len(_STAT_KEYS)))
    col = {k: i for i, k in enumerate(_STAT_KEYS)}
    reasons = Counter()
    cal = [[0, 0, 0.0] for _ in range(len(_CAL_EDGES) - 1)]
    for r in confirmed:
        i = index.get((r["source_id"], r["table_id"], r["shoe_id"]))
        if i is None:
            continue
        row = per_shoe[i]
        scored = r["seat_status"] == "scored"
        if scored:
            net = r["net_tenths"] / 10.0
            row[col["n_base"]] += 1
            row[col["net_base"]] += net
            if r["selected"]:
                row[col["n_sel"]] += 1
                row[col["net_sel"]] += net
                row[col["com_sel"]] += r["committed"]
            else:
                row[col["n_non"]] += 1
                row[col["net_non"]] += net
        elif r["selected"]:
            reasons[r["seat_reason"]] += 1
        high = r["first_exposed_high"]
        if high is not None and r["p_high_model"] is not None:
            y, p = float(high), r["p_high_model"]
            row[col["m_all"]] += 1
            row[col["b_model"]] += (p - y) ** 2
            row[col["b_const"]] += (FRESH_SHOE_P_HIGH - y) ** 2
            if r["selected"]:
                row[col["m_sel"]] += 1
                row[col["k_sel"]] += y
            else:
                row[col["m_non"]] += 1
                row[col["k_non"]] += y
            for b in range(len(cal)):
                if _CAL_EDGES[b] <= p < _CAL_EDGES[b + 1]:
                    cal[b][0] += 1
                    cal[b][1] += int(y)
                    cal[b][2] += p
                    break
    return per_shoe, cal, reasons


def analyse_split(raw: dict, split: str, n_boot: int, seed: int) -> dict:
    rounds = [r for r in raw["rounds"] if r["split"] == split]
    confirmed = [r for r in rounds if r["boundary"] == "confirmed"]
    shoes = {k: v for k, v in raw["shoes"].items() if v["split"] == split}
    col = {k: i for i, k in enumerate(_STAT_KEYS)}
    selected = [r for r in confirmed if r["selected"]]
    per_shoe, cal, reasons = shoe_matrix(raw, split)

    totals = {k: float(per_shoe[:, i].sum()) for k, i in col.items()}
    boot = _bootstrap(per_shoe, n_boot, seed)
    scored_selected = [r for r in selected if r["seat_status"] == "scored"]
    unknown_selected = [r for r in selected if r["seat_status"] != "scored"]

    def _rate(rs):
        rs = [r for r in rs if r["first_exposed_high"] is not None]
        k = sum(1 for r in rs if r["first_exposed_high"])
        return wilson(k, len(rs))

    def _mean_p(rs):
        ps = [r["p_high_model"] for r in rs if r["p_high_model"] is not None]
        return float(np.mean(ps)) if ps else None

    seconds = sum((v["last_ts"] - v["first_ts"]) for v in shoes.values() if v["first_ts"] is not None and v["last_ts"] is not None)
    n_conf = len(confirmed)
    return {
        "split": split,
        "coverage": {
            "shoes_with_confirmed_boundary": len(shoes),
            "rounds_in_split": len(rounds),
            "rounds_with_confirmed_boundary": n_conf,
            "rounds_selected": len(selected),
            "selected_fraction": wilson(len(selected), n_conf),
            "selected_rounds_scored": len(scored_selected),
            "selected_rounds_outcome_unknown": len(unknown_selected),
            "unknown_reasons": dict(reasons),
            "share_of_selected_rounds_scored": wilson(len(scored_selected), len(selected)),
            "every_round_baseline_scored": int(totals["n_base"]),
            "observation_hours": seconds / 3600.0 if seconds else None,
            "rounds_per_hour": (n_conf / (seconds / 3600.0)) if seconds else None,
        },
        "outcomes": {
            "note": "Net per $1 initial stake on rounds where the record supports the recorded seat's result.",
            "selected": {"wagers": int(totals["n_sel"]), "net": totals["net_sel"], "money_wagered": totals["com_sel"], **boot["net_per_wager_selected"]},
            "not_selected": {"wagers": int(totals["n_non"]), "net": totals["net_non"], **boot["net_per_wager_not_selected"]},
            "every_round": {"wagers": int(totals["n_base"]), "net": totals["net_base"], **boot["net_per_wager_every_round"]},
            "selected_minus_not_selected": boot["selected_minus_not_selected"],
            "per_dollar_committed_selected": boot["net_per_dollar_committed_selected"],
            "bankroll": _bankroll(scored_selected),
        },
        "prediction": {
            "event": "first exposed card of the round is a ten-value card or an ace",
            "fresh_deck_probability": FRESH_SHOE_P_HIGH,
            "selected": {"observed": _rate(selected), "mean_model_probability": _mean_p(selected), "bootstrap": boot["first_card_high_selected"]},
            "not_selected": {"observed": _rate([r for r in confirmed if not r["selected"]]), "mean_model_probability": _mean_p([r for r in confirmed if not r["selected"]]), "bootstrap": boot["first_card_high_not_selected"]},
            "selected_minus_not_selected": boot["first_card_high_selected_minus_not_selected"],
            "selected_minus_fresh_deck": boot["first_card_high_selected_minus_fresh_deck"],
            "model_based": {
                "note": "Model-based estimate, kept separate from observed frequencies: p = (120 - high cards seen) / (312 - cards seen).",
                "rounds": int(totals["m_all"]),
                "brier_model": totals["b_model"] / totals["m_all"] if totals["m_all"] else None,
                "brier_constant_5_13": totals["b_const"] / totals["m_all"] if totals["m_all"] else None,
                "brier_model_minus_constant": boot["brier_model_minus_constant"],
                "calibration": [
                    {"p_from": _CAL_EDGES[b], "p_to": _CAL_EDGES[b + 1], "rounds": c[0],
                     "mean_model_probability": (c[2] / c[0]) if c[0] else None, "observed": wilson(c[1], c[0])}
                    for b, c in enumerate(cal)
                ],
            },
        },
        "selection_bias_check": {
            "note": "If scored and unknown selected rounds differ in what the observer saw, the scored subset is not representative.",
            "scored": {"rounds": len(scored_selected), "mean_model_probability": _mean_p(scored_selected), "first_card_high": _rate(scored_selected)},
            "outcome_unknown": {"rounds": len(unknown_selected), "mean_model_probability": _mean_p(unknown_selected), "first_card_high": _rate(unknown_selected)},
        },
        "resampling": {
            "unit": "whole shoe", "shoes": len(shoes), "resamples": n_boot if len(shoes) >= MIN_SHOES_FOR_INTERVAL else 0,
            "caution": (
                f"only {len(shoes)} independent shoes: no interval is reported (at least {MIN_SHOES_FOR_INTERVAL} are required)"
                if len(shoes) < MIN_SHOES_FOR_INTERVAL
                else ("fewer than 30 shoes: treat the intervals as rough" if len(shoes) < 30 else None)
            ),
        },
    }


def analyse(raw: dict, imp: ImportResult, *, unlock_holdout: bool, n_boot: int = 2000, seed: int = 12345) -> dict:
    plan = raw["plan"]
    excl = Counter(e["reason"].split(":")[0].split(" (")[0] for e in raw["exclusions"])
    unknown_boundary_rounds = sum(1 for d in raw["decisions"] if d["boundary"] != "confirmed")
    out = {
        "data": {
            "tables": raw["tables"], "events_read": imp.rows_read, "rows_rejected_by_importer": len(imp.rejections),
            "shoes_total": plan["shoes_total"], "shoes_exploration": plan["shoes_exploration"], "shoes_holdout": plan["shoes_holdout"],
            "split_ordered_by": plan["ordered_by"], "holdout_starts_at": plan["holdout_starts_at"],
            "holdout_unlocked": unlock_holdout, "holdout_shoes_left_sealed": raw["sealed_shoes"],
            "holdout_rounds_left_sealed": raw["sealed_rounds"],
            "rounds_decided": len(raw["decisions"]),
            "rounds_with_unknown_boundary_or_rejected_record": unknown_boundary_rounds,
            "repeated_views_removed": len(imp.repeated_views),
            "has_timestamps": imp.has_timestamps,
            "hours_before_first_confirmed_shuffle": raw["unknown_seconds"] / 3600.0 if raw["unknown_seconds"] else 0.0,
        },
        "exclusions": {"count": len(raw["exclusions"]), "by_reason": dict(excl), "first": raw["exclusions"][:20]},
        "importer_rejections": imp.rejections[:20],
        "exploration": analyse_split(raw, "exploration", n_boot, seed),
        "holdout": analyse_split(raw, "holdout", n_boot, seed + 1) if unlock_holdout else {
            "split": "holdout", "status": "sealed",
            "note": "Reserved shoes were not read. Run again with --unlock-holdout to evaluate them once.",
        },
    }
    return out


# ------------------------------------------------------------------- CLI glue


def _write_csv(path: Path, columns, rows) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def run_replay(
    csv_path: Path, out_dir: Path, *, seat: str = "1", rules_path: Path | None = None, estimator: str = "pool",
    gap_policy: str = "skip", holdout_fraction: float = 0.5, unlock_holdout: bool = False, audit: int = 0,
    n_boot: int = 2000, seed: int = 12345,
) -> dict:
    csv_path, out_dir = Path(csv_path), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    # 1. freeze the strategy on disk before a single event is read
    frozen = strategy_fingerprint()
    frozen["frozen_at_utc"] = now_utc()
    write_json(out_dir / "frozen_strategy.json", frozen)

    rule_sets = load_rule_sets(rules_path)
    imp = read_events(csv_path)

    # 2. the decision log is written while the replay runs, one line per decision
    with open(out_dir / "decision_log.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=DECISION_COLUMNS, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()

        def on_decision(d):
            writer.writerow(d)
            f.flush()

        raw = replay_streams(
            imp, seat=seat, rule_sets=rule_sets, estimator=estimator, gap_policy=gap_policy,
            holdout_fraction=holdout_fraction, unlock_holdout=unlock_holdout, audit_rounds=audit, on_decision=on_decision,
        )

    summary = analyse(raw, imp, unlock_holdout=unlock_holdout, n_boot=n_boot, seed=seed)
    _write_csv(out_dir / "rounds.csv", ROUND_COLUMNS, raw["rounds"])
    _write_csv(out_dir / "exclusions.csv", ["source_id", "table_id", "shoe_id", "round_id", "event_index", "line", "scope", "reason"], raw["exclusions"])
    _write_csv(out_dir / "importer_rejections.csv", ["line", "table_id", "event_index", "reason"], imp.rejections)
    if raw["audit"]:
        (out_dir / "audit.txt").write_text("\n\n".join(raw["audit"]) + "\n", encoding="utf-8")
    sources = sorted({k[0] for k in imp.streams})
    input_sha = sha256_file(csv_path)
    unlock_log = out_dir / "holdout_unlock_log.jsonl"
    earlier = []
    if unlock_log.exists():
        for line in unlock_log.read_text(encoding="utf-8").splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if entry.get("input_sha256") == input_sha:
                earlier.append(entry)
    if unlock_holdout:
        with open(unlock_log, "a", encoding="utf-8") as f:
            f.write(json.dumps({
                "opened_utc": now_utc(), "input_sha256": input_sha, "frozen_strategy_sha256": frozen["sha256"],
                "options": {"seat": seat, "estimator": estimator, "gap_policy": gap_policy, "holdout_fraction": holdout_fraction},
            }) + "\n")
    summary["data"]["holdout_openings_before_this_run"] = len(earlier)
    summary["data"]["holdout_opened_earlier_with_other_strategy_or_options"] = sum(
        1 for e in earlier if e.get("frozen_strategy_sha256") != frozen["sha256"]
        or e.get("options") != {"seat": seat, "estimator": estimator, "gap_policy": gap_policy, "holdout_fraction": holdout_fraction}
    )
    manifest = {
        "created_utc": now_utc(), "input_file": str(csv_path), "input_sha256": input_sha,
        "sources": sources, "synthetic": all(s.upper().startswith("SYNTHETIC") for s in sources) if sources else None,
        "options": {"seat": seat, "estimator": estimator, "gap_policy": gap_policy, "holdout_fraction": holdout_fraction,
                    "unlock_holdout": unlock_holdout, "bootstrap_resamples": n_boot, "bootstrap_seed": seed},
        "frozen_strategy_sha256": frozen["sha256"], "rule_sets": rule_sets,
        "code_version": code_version(), "environment": environment(),
    }
    write_json(out_dir / "manifest.json", manifest)
    result = {"manifest": manifest, "summary": summary, "audit": raw["audit"], "out_dir": str(out_dir)}
    write_json(out_dir / "summary.json", result)
    return result


def run_replay_command(args) -> dict:
    csv_path = Path(args.csv)
    out_dir = Path(args.out) if args.out else ROOT / "runs" / f"replay_{csv_path.stem}"
    return run_replay(
        csv_path, out_dir, seat=args.seat, rules_path=args.rules, estimator=args.estimator, gap_policy=args.gap_policy,
        holdout_fraction=args.holdout_fraction, unlock_holdout=args.unlock_holdout, audit=args.audit,
        n_boot=args.bootstrap, seed=args.seed,
    )


def _ci(b: dict, scale: float = 1.0, fmt: str = "{:+.4f}") -> str:
    if b.get("point") is None:
        return "n/a"
    text = fmt.format(scale * b["point"])
    if b.get("lo") is not None:
        text += f"  [{fmt.format(scale * b['lo'])}, {fmt.format(scale * b['hi'])}]"
    return text


def print_split(s: dict) -> None:
    if s.get("status") == "sealed":
        print(f"\n[{s['split']}]  SEALED - {s['note']}")
        return
    c, o, p = s["coverage"], s["outcomes"], s["prediction"]
    print(f"\n[{s['split']}]  {c['shoes_with_confirmed_boundary']} shoes, {c['rounds_with_confirmed_boundary']} rounds with a confirmed boundary"
          + (f", {c['observation_hours']:.2f} hours observed" if c["observation_hours"] else ""))
    print(f"  selected rounds: {c['rounds_selected']}  scored: {c['selected_rounds_scored']}  outcome unknown: {c['selected_rounds_outcome_unknown']} {c['unknown_reasons'] or ''}")
    print(f"  net per $1 wager, selected rounds:      {_ci(o['selected'])}   ({o['selected']['wagers']} wagers)")
    print(f"  net per $1 wager, not selected:         {_ci(o['not_selected'])}   ({o['not_selected']['wagers']} wagers)")
    print(f"  selected minus not selected:            {_ci(o['selected_minus_not_selected'])}")
    b = o["bankroll"]
    print(f"  pretend bankroll: ${b['start']:.0f} -> ${b['final_balance']:.2f} over {b['wagers']} wagers, max drawdown ${b['max_drawdown']:.2f}")
    sel, non = p["selected"], p["not_selected"]
    if sel["observed"]["p"] is not None:
        print(f"  first exposed card ten/ace, selected:   {100 * sel['observed']['p']:.2f}%  (n={sel['observed']['n']}, model says {100 * (sel['mean_model_probability'] or 0):.2f}%)")
    if non["observed"]["p"] is not None:
        print(f"  first exposed card ten/ace, others:     {100 * non['observed']['p']:.2f}%  (n={non['observed']['n']})   fresh deck 38.46%")
    print(f"  selected minus fresh-deck 5/13:         {_ci(p['selected_minus_fresh_deck'], 100.0, '{:+.2f}')} percentage points")
    print(f"  Brier score, model minus constant 5/13: {_ci(p['model_based']['brier_model_minus_constant'], 1.0, '{:+.6f}')}   (negative = model predicts better)")
    if s["resampling"]["caution"]:
        print(f"  caution: {s['resampling']['caution']}")


def print_replay(res: dict) -> None:
    m, s = res["manifest"], res["summary"]
    d = s["data"]
    print(f"replay of {m['input_file']}")
    print(f"  sha256 {m['input_sha256'][:16]}...   sources: {', '.join(m['sources'])}")
    if m["synthetic"]:
        print("  NOTE: SYNTHETIC data. This demonstrates the tool; it is not evidence about any real table.")
    print(f"  frozen strategy sha256 {m['frozen_strategy_sha256'][:16]}... (written before the file was read)")
    print(f"  {d['tables']} table(s), {d['events_read']} events, {d['shoes_total']} confirmed shoes: "
          f"{d['shoes_exploration']} exploration / {d['shoes_holdout']} holdout (split by {d['split_ordered_by']})")
    print(f"  rounds decided: {d['rounds_decided']}   unknown boundary or rejected record: {d['rounds_with_unknown_boundary_or_rejected_record']}"
          f"   sealed holdout rounds: {d['holdout_rounds_left_sealed']}")
    print(f"  importer rejections: {d['rows_rejected_by_importer']}   replay exclusions: {s['exclusions']['count']} {s['exclusions']['by_reason'] or ''}")
    if d.get("holdout_openings_before_this_run"):
        print(f"  WARNING: the reserved shoes of this file were already opened {d['holdout_openings_before_this_run']} time(s) "
              f"({d['holdout_opened_earlier_with_other_strategy_or_options']} with a different strategy or options). "
              "Only the first opening is a clean test.")
    print_split(s["exploration"])
    print_split(s["holdout"])
    if res["audit"]:
        print("\nAudit trail (selected rounds):\n")
        print("\n\n".join(res["audit"]))
    print(f"\noutputs in {res['out_dir']}")
