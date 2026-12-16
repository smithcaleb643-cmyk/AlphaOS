"""Statistics used by the reports.  All intervals are two-sided 95% unless stated.

Three different outcomes are kept apart on purpose:
  * the average net result             (mean, with a normal-theory interval)
  * how often a session finishes ahead (proportion, with a Wilson interval)
  * how long it takes                  (rounds observed per session)

A session is the independent unit.  Rounds inside a session share a shoe and
are not independent, so nothing here treats rounds as independent draws: ratio
statistics (net per wager, net per observed round) use a per-session
linearisation, and resampling is done over whole sessions or whole shoes.
"""
from __future__ import annotations

import math

import numpy as np

Z95 = 1.959963984540054


def mean_ci(x, z: float = Z95) -> dict:
    x = np.asarray(x, dtype=np.float64)
    n = int(x.size)
    if n == 0:
        return {"n": 0, "mean": None, "sd": None, "se": None, "lo": None, "hi": None}
    mean = float(x.mean())
    sd = float(x.std(ddof=1)) if n > 1 else 0.0
    se = sd / math.sqrt(n) if n > 1 else 0.0
    return {"n": n, "mean": mean, "sd": sd, "se": se, "lo": mean - z * se, "hi": mean + z * se}


def wilson(k: int, n: int, z: float = Z95) -> dict:
    """Wilson score interval for a proportion."""
    if n == 0:
        return {"k": 0, "n": 0, "p": None, "lo": None, "hi": None}
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return {"k": int(k), "n": int(n), "p": p, "lo": max(0.0, centre - half), "hi": min(1.0, centre + half)}


def ratio_ci(num, den, scale: float = 1.0, z: float = Z95) -> dict:
    """Ratio of sums, scale * sum(num) / sum(den), with a per-session linearised interval.

    Example: net per initial wager = sum(net) / sum(wagers scored).  Sessions
    are the independent units; a session with no wagers contributes (0, 0).
    """
    num = np.asarray(num, dtype=np.float64)
    den = np.asarray(den, dtype=np.float64)
    n = int(num.size)
    total_den = float(den.sum())
    if n < 2 or total_den <= 0:
        return {"n": n, "ratio": None, "se": None, "lo": None, "hi": None, "denominator": total_den}
    r = float(num.sum()) / total_den
    resid = num - r * den
    se = math.sqrt(float((resid * resid).sum()) * n / (n - 1)) / total_den
    return {
        "n": n, "ratio": scale * r, "se": scale * se, "lo": scale * (r - z * se), "hi": scale * (r + z * se),
        "denominator": total_den,
    }


def paired_diff(a, b, z: float = Z95) -> dict:
    """Mean of a - b over paired sessions (same cards or same random streams)."""
    d = np.asarray(a, dtype=np.float64) - np.asarray(b, dtype=np.float64)
    out = mean_ci(d, z)
    out["z"] = out["mean"] / out["se"] if out["se"] else None
    return out


def two_sample_z(mean_a: float, se_a: float, mean_b: float, se_b: float) -> dict:
    """Difference of two independent estimates with a two-sided normal p-value."""
    se = math.hypot(se_a, se_b)
    diff = mean_a - mean_b
    zval = diff / se if se > 0 else float("nan")
    p = math.erfc(abs(zval) / math.sqrt(2)) if se > 0 else float("nan")
    return {"diff": diff, "se": se, "z": zval, "p_two_sided": p}


def quantiles(x, qs=(0.05, 0.25, 0.5, 0.75, 0.95)) -> dict:
    x = np.asarray(x, dtype=np.float64)
    if x.size == 0:
        return {f"p{int(round(q * 100)):02d}": None for q in qs}
    vals = np.quantile(x, qs)
    return {f"p{int(round(q * 100)):02d}": float(v) for q, v in zip(qs, vals)}


def histogram(x, lo: float, hi: float, width: float) -> dict:
    """Fixed-width histogram; values outside [lo, hi) go to the end bins."""
    x = np.asarray(x, dtype=np.float64)
    edges = np.arange(lo, hi + width / 2, width)
    clipped = np.clip(x, lo, hi - width / 2)
    counts, _ = np.histogram(clipped, bins=edges)
    return {"lo": lo, "width": width, "counts": [int(c) for c in counts]}


def bootstrap_clusters(clusters, statistic, n_boot: int = 2000, seed: int = 12345, z_level: float = 0.95) -> dict:
    """Percentile bootstrap that resamples whole clusters (shoes or sessions).

    `clusters` is a list; each element is whatever `statistic` needs for one
    independent unit.  `statistic(list_of_clusters)` returns a float or None.
    Paired strategies stay paired because a resampled cluster carries all of
    its strategies' results with it.
    """
    n = len(clusters)
    point = statistic(clusters) if n else None
    if n < 2:
        return {"n_clusters": n, "point": point, "lo": None, "hi": None, "n_boot": 0}
    rng = np.random.default_rng(seed)
    values = []
    for _ in range(n_boot):
        idx = rng.integers(0, n, size=n)
        v = statistic([clusters[i] for i in idx])
        if v is not None and not (isinstance(v, float) and math.isnan(v)):
            values.append(v)
    if len(values) < max(20, n_boot // 10):
        return {"n_clusters": n, "point": point, "lo": None, "hi": None, "n_boot": len(values)}
    alpha = (1 - z_level) / 2
    lo, hi = np.quantile(values, [alpha, 1 - alpha])
    return {"n_clusters": n, "point": point, "lo": float(lo), "hi": float(hi), "n_boot": len(values)}


def required_n_for_mean(effect: float, sd: float, power: float = 0.8, alpha: float = 0.05) -> float:
    """Independent observations needed to detect a mean shift of `effect` (two-sided z test)."""
    if effect == 0:
        return float("inf")
    za = _norm_ppf(1 - alpha / 2)
    zb = _norm_ppf(power)
    return ((za + zb) * sd / effect) ** 2


def _norm_ppf(p: float) -> float:
    """Inverse standard normal CDF (Acklam's rational approximation, |error| < 1.2e-9)."""
    a = [-3.969683028665376e01, 2.209460984245205e02, -2.759285104469687e02, 1.383577518672690e02,
         -3.066479806614716e01, 2.506628277459239e00]
    b = [-5.447609879822406e01, 1.615858368580409e02, -1.556989798598866e02, 6.680131188771972e01,
         -1.328068155288572e01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e00, -2.549732539343734e00,
         4.374664141464968e00, 2.938163982698783e00]
    d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e00, 3.754408661907416e00]
    plow, phigh = 0.02425, 1 - 0.02425
    if p < plow:
        q = math.sqrt(-2 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    if p > phigh:
        q = math.sqrt(-2 * math.log(1 - p))
        return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    q = p - 0.5
    r = q * q
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1)
