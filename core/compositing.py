"""Compositing of drillhole intervals to fixed-length intervals. Pure Python.

Composites start at the first sampled depth of each hole and are length-weighted means of the overlapping raw
intervals. Rules: how to treat gaps (missing intervals), how much of a composite must be covered by data, and what to
do with the short composite at the end of a hole."""
import math

from .util import Cancelled

GAP_MODES = ("skip", "zero")
REMAINDER_MODES = ("keep", "merge", "drop")


def composite_intervals(intervals, length, gap_mode="skip", remainder="merge", min_fraction=0.5,
                        min_coverage=0.0, cancelled=None):
    """intervals: [(hole, from, to, value)] with numeric values -> (composites, info).

    gap_mode: 'skip' = gaps are ignored (mean of the sampled part), 'zero' = gaps count as grade 0.
    remainder: what happens to the last composite of a hole when it is shorter than min_fraction * length:
      'keep' (as it is), 'merge' (joined to the previous composite), 'drop'.
    min_coverage: composites with less than this fraction of their length covered by samples are dropped.
    Overlapping raw intervals are both counted (their overlap lengths add up). Returns composites
    [(hole, from, to, value)] sorted by hole and depth and info {'in', 'out', 'holes', 'dropped'}."""
    if not (math.isfinite(length) and length > 0):
        raise ValueError("Composite length must be positive.")
    if gap_mode not in GAP_MODES:
        raise ValueError("Unknown gap mode: %r (allowed: %s)" % (gap_mode, ", ".join(GAP_MODES)))
    if remainder not in REMAINDER_MODES:
        raise ValueError("Unknown remainder mode: %r (allowed: %s)" % (remainder, ", ".join(REMAINDER_MODES)))
    if not (0.0 <= min_fraction <= 1.0 and 0.0 <= min_coverage <= 1.0):
        raise ValueError("Minimum fractions must be between 0 and 1.")
    by_hole = {}
    for hid, f, t, v in intervals:
        if t > f:
            by_hole.setdefault(hid, []).append((f, t, v))
    out, dropped = [], 0
    for n, hid in enumerate(sorted(by_hole)):
        if cancelled and n % 50 == 0 and cancelled():
            raise Cancelled()
        items = by_hole[hid]
        lo = min(f for f, _, _ in items)
        hi = max(t for _, t, _ in items)
        nbins = max(1, int(math.ceil((hi - lo) / length - 1e-9)))
        if nbins > 1000000:
            raise ValueError("Composite length is too small for hole %s (more than 1,000,000 composites)." % hid)
        sw = [0.0] * nbins
        swv = [0.0] * nbins
        for f, t, v in items:
            k0 = int((f - lo) // length)
            k1 = min(nbins - 1, int((t - lo - 1e-12) // length))
            for k in range(max(0, k0), k1 + 1):
                a = max(f, lo + k * length)
                b = min(t, lo + (k + 1) * length)
                if b > a:
                    sw[k] += b - a
                    swv[k] += (b - a) * v
        bins = []                      # [from, to, covered length, sum(length * value)]
        for k in range(nbins):
            a, b = lo + k * length, min(lo + (k + 1) * length, hi)
            bins.append([a, b, min(sw[k], b - a), swv[k] * (min(sw[k], b - a) / sw[k] if sw[k] > 0 else 0.0)])
        if len(bins) > 1 and bins[-1][1] - bins[-1][0] < min_fraction * length - 1e-12:
            if remainder == "drop":
                bins.pop()
                dropped += 1
            elif remainder == "merge":
                last = bins.pop()
                prev = bins[-1]
                prev[1] = last[1]
                prev[2] += last[2]
                prev[3] += last[3]
        for a, b, cov, tot in bins:
            span = b - a
            if cov <= 1e-12 or (span > 0 and cov / span < min_coverage - 1e-12):
                dropped += 1
                continue
            out.append((hid, a, b, tot / (span if gap_mode == "zero" else cov)))
    return out, {"in": sum(len(v) for v in by_hole.values()), "out": len(out), "holes": len(by_hole),
                 "dropped": dropped}
