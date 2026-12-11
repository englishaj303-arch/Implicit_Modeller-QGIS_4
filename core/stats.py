"""Basic statistics, histogram and linear regression (no numpy/pandas)."""
import math
from .util import percentile


def apply_top_cut(values, top_cut, mode="cap"):
    """Top cut: 'cap' = values above the limit are replaced by the limit (common in the
    mining industry); 'exclude' = values above the limit are dropped."""
    if mode not in ("cap", "exclude"):
        raise ValueError("Unknown Top Cut mode: %r (allowed: 'cap' or 'exclude')" % (mode,))
    if top_cut is None:
        return list(values)
    if mode == "exclude":
        return [v for v in values if v <= top_cut]
    return [min(v, top_cut) for v in values]


def describe(values, top_cut=None, mode="cap"):
    """Returns a dict count/mean/std/min/25%/50%/75%/max (std with ddof=1 like pandas)."""
    vals = sorted(apply_top_cut(values, top_cut, mode))
    n = len(vals)
    if n == 0:
        return {k: float("nan") for k in ("count", "mean", "std", "min", "25%", "50%", "75%", "max")}
    mean = math.fsum(vals) / n
    std = math.sqrt(math.fsum((v - mean) ** 2 for v in vals) / (n - 1)) if n > 1 else float("nan")
    return {
        "count": float(n), "mean": mean, "std": std, "min": vals[0],
        "25%": percentile(vals, 25), "50%": percentile(vals, 50),
        "75%": percentile(vals, 75), "max": vals[-1],
    }


def histogram(values, bins=20, top_cut=None, vmin=None, mode="cap"):
    """Returns (edges[bins+1], counts[bins]). vmin = lower bound (values below it are dropped)."""
    vals = apply_top_cut(values, top_cut, mode)
    if vmin is not None:
        vals = [v for v in vals if v >= vmin]
    bins = max(1, int(bins))
    if not vals:
        return [0.0, 1.0], [0]
    lo, hi = min(vals), max(vals)
    span = max(hi - lo, max(1.0, abs(lo)) * 1e-9)
    hi = lo + span
    w = span / bins
    if w <= 0:
        return [lo, lo + 1.0], [len(vals)]
    counts = [0] * bins
    for v in vals:
        i = int((v - lo) / w)
        counts[min(i, bins - 1)] += 1
    return [lo + i * w for i in range(bins + 1)], counts


def linear_fit(xs, ys):
    """Least squares: (slope, intercept, R^2) or None."""
    n = len(xs)
    if n < 2:
        return None
    mx, my = math.fsum(xs) / n, math.fsum(ys) / n
    sxx = math.fsum((x - mx) ** 2 for x in xs)
    sxy = math.fsum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=False))
    syy = math.fsum((y - my) ** 2 for y in ys)
    if sxx < 1e-300:
        return None
    slope = sxy / sxx
    r2 = (sxy * sxy) / (sxx * syy) if syy > 1e-300 else 1.0
    return slope, my - slope * mx, r2


def boxplot_stats(values, top_cut=None, mode="cap"):
    """Tukey box plot numbers: dict q1/median/q3, whisker_low/whisker_high (furthest values within 1.5 IQR),
    outliers (sorted), mean, count. Raises ValueError for no values."""
    vals = sorted(apply_top_cut(values, top_cut, mode))
    if not vals:
        raise ValueError("No values for the box plot.")
    q1, med, q3 = percentile(vals, 25), percentile(vals, 50), percentile(vals, 75)
    iqr = q3 - q1
    lo_fence, hi_fence = q1 - 1.5 * iqr, q3 + 1.5 * iqr
    inside = [v for v in vals if lo_fence <= v <= hi_fence] or vals          # never empty (guards rounding)
    return {"q1": q1, "median": med, "q3": q3, "whisker_low": inside[0], "whisker_high": inside[-1],
            "outliers": [v for v in vals if v < lo_fence or v > hi_fence], "mean": math.fsum(vals) / len(vals),
            "count": len(vals)}


def cumulative_curve(values, top_cut=None, mode="cap", max_points=2000):
    """Cumulative frequency curve: [(value, percent of samples <= value)], thinned to at most max_points."""
    vals = sorted(apply_top_cut(values, top_cut, mode))
    n = len(vals)
    if n == 0:
        raise ValueError("No values for the cumulative curve.")
    pts = [(v, 100.0 * (i + 1) / n) for i, v in enumerate(vals)]
    if n > max_points:
        step = n / float(max_points)
        pts = [pts[min(n - 1, int(i * step))] for i in range(max_points - 1)] + [pts[-1]]
    return pts
