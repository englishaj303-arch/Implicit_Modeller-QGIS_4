"""Small helpers: number conversion, colours, percentiles."""
import math

PALETTE = [
    (228, 26, 28), (55, 126, 184), (77, 175, 74), (152, 78, 163),
    (255, 127, 0), (166, 86, 40), (247, 129, 191), (0, 150, 150),
    (153, 153, 153), (204, 204, 0), (100, 100, 255), (0, 100, 0),
]

_RAMP = [(68, 1, 84), (59, 82, 139), (33, 145, 140), (94, 201, 98), (253, 231, 37)]


class Cancelled(Exception):
    """Raised from long computations when the user pressed Cancel."""


def to_float(v):
    """Safe conversion to float; None for NULL / empty / non-numeric / NaN."""
    if v is None or isinstance(v, bool):      # a boolean is neither a coordinate nor a measurement
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return f


def category_colors(categories):
    """Stable assignment of colours to categories (in the order they arrived)."""
    return {c: PALETTE[i % len(PALETTE)] for i, c in enumerate(categories)}


def ramp_color(t):
    """t v <0,1> -> (r,g,b), viridis-like."""
    t = 0.0 if math.isnan(t) else min(1.0, max(0.0, t))
    pos = t * (len(_RAMP) - 1)
    i = min(int(pos), len(_RAMP) - 2)
    f = pos - i
    a, b = _RAMP[i], _RAMP[i + 1]
    return tuple(int(round(a[k] + (b[k] - a[k]) * f)) for k in range(3))


def percentile(sorted_vals, q):
    """Linear interpolation (same as the pandas/numpy default). q in <0,100>."""
    n = len(sorted_vals)
    if n == 0:
        return float("nan")
    if n == 1:
        return sorted_vals[0]
    pos = (n - 1) * q / 100.0
    lo = int(math.floor(pos))
    hi = min(lo + 1, n - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)


def nice_ticks(vmin, vmax, target=6):
    """Nice axis values for charts."""
    if not (math.isfinite(vmin) and math.isfinite(vmax)) or vmax - vmin < 1e-300:
        return [vmin] if math.isfinite(vmin) else []
    raw = (vmax - vmin) / max(1, target)
    if raw < 1e-280:
        return [vmin, vmax]
    mag = 10 ** math.floor(math.log10(raw))
    step = raw
    for m in (1, 2, 2.5, 5, 10):
        if raw <= m * mag:
            step = m * mag
            break
    if not step > 0 or (vmax - vmin) / step > 10000:   # guard against an infinite loop
        return [vmin, vmax]
    start = math.ceil(vmin / step - 1e-9) * step
    out = []
    v = start
    while v <= vmax + step * 1e-9:
        out.append(round(v, 12))
        v += step
    return out


def fmt_num(v):
    if math.isnan(v):
        return "nan"
    if math.isinf(v):
        return "inf" if v > 0 else "-inf"
    a = abs(v)
    if a != 0 and (a >= 1e6 or a < 1e-3):
        return "%.3g" % v
    if a >= 100:
        return "%.0f" % v
    return ("%.4f" % v).rstrip("0").rstrip(".")
