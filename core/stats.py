"""Základní statistiky, histogram a lineární regrese (bez numpy/pandas)."""
import math
from .util import percentile


def apply_top_cut(values, top_cut, mode="cap"):
    """Top cut: 'cap' = hodnoty nad limitem se nahradí limitem (běžné v těžebním
    průmyslu); 'exclude' = hodnoty nad limitem se vyřadí."""
    if mode not in ("cap", "exclude"):
        raise ValueError("Neznámý režim Top Cut: %r (povoleno 'cap' nebo 'exclude')" % (mode,))
    if top_cut is None:
        return list(values)
    if mode == "exclude":
        return [v for v in values if v <= top_cut]
    return [min(v, top_cut) for v in values]


def describe(values, top_cut=None, mode="cap"):
    """Vrací slovník count/mean/std/min/25%/50%/75%/max (std s ddof=1 jako pandas)."""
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
    """Vrací (hrany[bins+1], počty[bins]). vmin = spodní mez (hodnoty pod ní se vyřadí)."""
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
    """Metoda nejmenších čtverců: (sklon, úsek, R²) nebo None."""
    n = len(xs)
    if n < 2:
        return None
    mx, my = math.fsum(xs) / n, math.fsum(ys) / n
    sxx = math.fsum((x - mx) ** 2 for x in xs)
    sxy = math.fsum((x - mx) * (y - my) for x, y in zip(xs, ys))
    syy = math.fsum((y - my) ** 2 for y in ys)
    if sxx < 1e-300:
        return None
    slope = sxy / sxx
    r2 = (sxy * sxy) / (sxx * syy) if syy > 1e-300 else 1.0
    return slope, my - slope * mx, r2
