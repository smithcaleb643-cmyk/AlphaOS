"""Turn session records into the metrics the brief asks for (section 4.3).

Dollar amounts are floats here; the records themselves stay in integer tenths.
Results per 100 *scored* wagers and per 100 *observed* rounds are separate
entries and are never mixed.
"""
from __future__ import annotations

import numpy as np

from .core import PATH_EMPTY
from .rules import SimConfig
from .sim import (
    F_BLOCKED,
    F_BROKE,
    F_CAPPED,
    F_CTL_SHORT,
    F_INCOMPLETE,
    F_REG_SHORT,
    F_SIXFIVE_SHORT,
    IDX,
)
from .stats import histogram, mean_ci, paired_diff, quantiles, ratio_ci, wilson


def _outcome(net: np.ndarray) -> dict:
    n = len(net)
    return {
        "ahead": wilson(int((net > 0).sum()), n),
        "tied": wilson(int((net == 0).sum()), n),
        "behind": wilson(int((net < 0).sum()), n),
    }


def _dist(x: np.ndarray) -> dict:
    out = mean_ci(x)
    out.update(quantiles(x, (0.05, 0.25, 0.5, 0.75, 0.95)))
    out["median"] = out["p50"]
    out["min"] = float(x.min()) if x.size else None
    out["max"] = float(x.max()) if x.size else None
    return out


def summarize(recs: np.ndarray, cfg: SimConfig, paths: np.ndarray | None = None) -> dict:
    r = np.asarray(recs).astype(np.int64)
    n = len(r)
    start = cfg.start_balance_tenths / 10.0
    net = r[:, IDX["net"]] / 10.0
    scored = r[:, IDX["scored"]]
    observed = r[:, IDX["observed"]]
    committed = r[:, IDX["committed"]].astype(np.float64)
    flags = r[:, IDX["flags"]]
    incomplete = (flags & F_INCOMPLETE) != 0
    complete = ~incomplete

    out: dict = {
        "sessions": n,
        "start_balance": start,
        "target_wagers": cfg.target_wagers,
        "observation_limit": cfg.max_observed or None,
        # ---- outcome 1: average net result (all sessions, complete or not)
        "net": _dist(net),
        "final_balance_mean": start + float(net.mean()) if n else None,
        # ---- outcome 2: how often the session ends ahead
        **_outcome(net),
        "down_10_or_more": wilson(int((net <= -10).sum()), n),
        # ---- outcome 3: how long it takes
        "observed_rounds": _dist(observed),
        "scored_wagers": _dist(scored),
        "skipped_rounds": mean_ci(observed - scored),
        "selected_fraction": ratio_ci(scored, observed),
        "observation_time": None,  # simulations carry no timestamps; see the replay report
        # ---- money
        "money_wagered": _dist(committed),
        "return_per_initial_wager": ratio_ci(net, scored),
        "return_per_dollar_committed": ratio_ci(net, committed),
        "net_per_100_scored_wagers": ratio_ci(net, scored, scale=100.0),
        "net_per_100_observed_rounds": ratio_ci(net, observed, scale=100.0),
        # ---- risk
        "max_drawdown": {**_dist(r[:, IDX["max_dd"]] / 10.0), **quantiles(r[:, IDX["max_dd"]] / 10.0, (0.9, 0.99))},
        "lowest_balance": quantiles(r[:, IDX["min_bal"]] / 10.0, (0.01, 0.05, 0.5)),
        "net_p05": float(np.quantile(net, 0.05)) if n else None,
        # ---- completeness
        "incomplete": {
            "sessions": wilson(int(incomplete.sum()), n),
            "never_bet": wilson(int((scored == 0).sum()), n),
            "hit_observation_limit": int(((flags & F_CAPPED) != 0).sum()),
            "stopped_below_one_dollar": int(((flags & F_BROKE) != 0).sum()),
        },
        "bankroll_affected": {
            "action_refused_sessions": int(((flags & F_BLOCKED) != 0).sum()),
            "stopped_below_one_dollar": int(((flags & F_BROKE) != 0).sum()),
            "play_all_short_sessions": int(((flags & F_REG_SHORT) != 0).sum()),
            "control_short_sessions": int(((flags & F_CTL_SHORT) != 0).sum()),
            "six_to_five_short_sessions": int(((flags & F_SIXFIVE_SHORT) != 0).sum()),
        },
        "unknown_boundary_rounds": mean_ci(r[:, IDX["unknown_rounds"]]),
        "histogram_net": histogram(net, -45.0, 45.0, 1.0),
        "histogram_max_drawdown": histogram(r[:, IDX["max_dd"]] / 10.0, 0.0, 45.0, 1.0),
        "histogram_observed": histogram(observed, 0.0, 3000.0, 50.0),
    }
    if incomplete.any() and complete.any():
        out["completed_sessions_only"] = {
            "note": "Sessions that reached the wager target. Conditioning on completion can bias the mean.",
            "net": _dist(net[complete]),
            **_outcome(net[complete]),
            "observed_rounds": _dist(observed[complete]),
        }

    # ---- fixed-time comparison: the first `window` observed rounds of every session
    ft_net = r[:, IDX["ft_net"]] / 10.0
    ft_bets = r[:, IDX["ft_bets"]]
    out["fixed_window"] = {
        "observed_rounds": cfg.window,
        "selected": {
            "wagers": _dist(ft_bets),
            "sessions_with_no_bet": wilson(int((ft_bets == 0).sum()), n),
            "net": _dist(ft_net),
            **_outcome(ft_net),
            "money_wagered": mean_ci(r[:, IDX["ft_committed"]]),
        },
    }
    if cfg.phantom_seat:
        reg_net = r[:, IDX["reg_net"]] / 10.0
        reg_committed = r[:, IDX["reg_committed"]].astype(np.float64)
        played = np.minimum(observed, cfg.window)
        out["fixed_window"]["play_every_round"] = {
            "net": _dist(reg_net),
            **_outcome(reg_net),
            "down_10_or_more": wilson(int((reg_net <= -10).sum()), n),
            "money_wagered": mean_ci(reg_committed),
            "return_per_initial_wager": ratio_ci(reg_net, played),
            "return_per_dollar_committed": ratio_ci(reg_net, reg_committed),
        }
        out["fixed_window"]["selected_minus_play_every_round"] = paired_diff(ft_net, reg_net)

        ctl_net = r[:, IDX["ctl_net"]] / 10.0
        out["shuffled_control"] = {
            "net": _dist(ctl_net),
            **_outcome(ctl_net),
            "down_10_or_more": wilson(int((ctl_net <= -10).sum()), n),
            "return_per_initial_wager": ratio_ci(ctl_net, scored),
        }
        out["selected_minus_shuffled_control"] = paired_diff(net, ctl_net)
        out["selected_minus_play_every_round_first_window"] = paired_diff(net, reg_net)

    if cfg.natural_payout_tenths == 15:
        net65 = (r[:, IDX["net"]] - 3 * r[:, IDX["natural_wins"]]) / 10.0
        out["six_to_five_derived"] = {
            "note": "Same selected rounds; $0.30 subtracted per winning natural.",
            "net": _dist(net65),
            **_outcome(net65),
            "down_10_or_more": wilson(int((net65 <= -10).sum()), n),
            "winning_naturals_per_session": mean_ci(r[:, IDX["natural_wins"]]),
            "paired_cost_of_six_to_five": paired_diff(net, net65),
        }

    if paths is not None and len(paths):
        out["balance_paths"] = _path_bands(np.asarray(paths), cfg)
    return out


def _path_bands(paths: np.ndarray, cfg: SimConfig) -> dict:
    """Quantile bands of the balance after each scored wager, from the stored sample of sessions."""
    p = paths.astype(np.float64)
    p[paths == PATH_EMPTY] = np.nan
    p /= 10.0
    steps = p.shape[1]
    bands = {k: [] for k in ("p05", "p25", "p50", "p75", "p95", "mean", "n")}
    for k in range(steps):
        col = p[:, k]
        col = col[~np.isnan(col)]
        bands["n"].append(int(col.size))
        if col.size == 0:
            for key in ("p05", "p25", "p50", "p75", "p95", "mean"):
                bands[key].append(None)
            continue
        q = np.quantile(col, [0.05, 0.25, 0.5, 0.75, 0.95])
        for key, v in zip(("p05", "p25", "p50", "p75", "p95"), q):
            bands[key].append(round(float(v), 2))
        bands["mean"].append(round(float(col.mean()), 3))
    samples = []
    for row in p[:24]:
        samples.append([None if np.isnan(v) else round(float(v), 1) for v in row])
    return {"sessions_in_sample": int(p.shape[0]), "start": cfg.start_balance_tenths / 10.0, "bands": bands, "samples": samples}
