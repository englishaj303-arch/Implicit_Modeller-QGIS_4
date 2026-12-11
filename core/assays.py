"""Assay values below / above the detection limit and checks of the from / to intervals. Pure Python.

Laboratories write results below the detection limit as '<0.01', '< 0.01', 'ND', 'BDL', sometimes as a negative number;
results above the upper limit as '>100'. A grade estimate cannot use text, and the usual practice is to replace a value
below the detection limit by half of that limit. The rules are kept in a DetectionPolicy."""
import math
import re

from .util import to_float

NEGATIVE_MODES = ("missing", "bdl")
OVERLAP_MODES = ("keep", "trim", "drop")
EMPTY_TOKENS = {"", "null", "none", "nan", "na", "n/a", "-", "--", "ns", "not sampled", "ni", "no sample", "n.s."}
BDL_TOKENS = {"nd", "n.d.", "bdl", "<dl", "blq", "<lod", "<loq", "lod", "loq", "below detection", "<d.l.", "< dl",
              "bd", "b.d.l."}
_LIMIT = re.compile(r"^\s*([<>])\s*=?\s*([-+]?(?:\d+[.,]?\d*|[.,]\d+)(?:[eE][-+]?\d+)?)\s*(?:[a-zA-Z%/]+)?\s*$")
_COMMA_NUMBER = re.compile(r"^[-+]?\d+,\d+$")


class DetectionPolicy:
    """How to turn laboratory text into numbers.

    bdl_factor: value used for '<limit' = limit * bdl_factor (0.5 = half of the limit; 0 = zero, 1 = the limit).
    adl_factor: value used for '>limit' = limit * adl_factor (1 = the limit).
    negative: 'missing' drops negative values (invalid grades), 'bdl' reads -0.01 as '<0.01' (a laboratory convention).
    default_limit: limit for 'ND' / 'BDL' written without a number (0 = such values are missing).
    overlaps: 'keep', 'trim' (the later of two overlapping intervals starts where the earlier ends) or 'drop' (the
    later one is removed)."""

    def __init__(self, bdl_factor=0.5, adl_factor=1.0, negative="missing", default_limit=0.0, overlaps="keep"):
        if not (math.isfinite(bdl_factor) and 0.0 <= bdl_factor <= 1.0):
            raise ValueError("The factor of the detection limit must be between 0 and 1.")
        if not (math.isfinite(adl_factor) and adl_factor >= 0.0):
            raise ValueError("The factor of the upper limit must not be negative.")
        if negative not in NEGATIVE_MODES:
            raise ValueError("Unknown mode for negative values: %r (allowed: %s)" % (negative, ", ".join(NEGATIVE_MODES)))
        if not (math.isfinite(default_limit) and default_limit >= 0.0):
            raise ValueError("The default detection limit must not be negative.")
        if overlaps not in OVERLAP_MODES:
            raise ValueError("Unknown mode for overlapping intervals: %r (allowed: %s)"
                             % (overlaps, ", ".join(OVERLAP_MODES)))
        self.bdl_factor, self.adl_factor = float(bdl_factor), float(adl_factor)
        self.negative, self.default_limit, self.overlaps = negative, float(default_limit), overlaps


def _number(text):
    """float from '0.5' / '0,5' / '1e-3'; None when it is not a number."""
    v = to_float(text)
    if v is None and _COMMA_NUMBER.match(text):
        v = to_float(text.replace(",", "."))
    return v


def parse_value(raw, policy):
    """(value or None, kind) of one assay cell.

    kind: 'ok', 'bdl' (below the limit, replaced), 'adl' (above the upper limit), 'bdl_nolimit' (ND without a limit and
    no default), 'negative' (dropped) or 'negative_bdl' (read as a limit), 'empty' (nothing there), 'invalid' (text that
    is not understood)."""
    if raw is None or isinstance(raw, bool):
        return None, "empty"
    if isinstance(raw, (int, float)):
        v = to_float(raw)
        return _signed(v, policy) if v is not None else (None, "empty")
    text = str(raw).strip()
    low = text.lower()
    if low in EMPTY_TOKENS:
        return None, "empty"
    m = _LIMIT.match(text)
    if m:
        limit = _number(m.group(2))
        if limit is None or limit < 0:
            return None, "invalid"
        if m.group(1) == "<":
            return limit * policy.bdl_factor, "bdl"
        return limit * policy.adl_factor, "adl"
    if low in BDL_TOKENS:
        if policy.default_limit > 0:
            return policy.default_limit * policy.bdl_factor, "bdl"
        return None, "bdl_nolimit"
    v = _number(text)
    if v is None:
        return None, "invalid"
    return _signed(v, policy)


def _signed(v, policy):
    if v < 0:
        if policy.negative == "bdl":
            return abs(v) * policy.bdl_factor, "negative_bdl"
        return None, "negative"
    return v, "ok"


KIND_ORDER = ("ok", "bdl", "adl", "negative_bdl", "bdl_nolimit", "negative", "empty", "invalid")


def new_counts():
    return {k: 0 for k in KIND_ORDER}


def count_messages(name, counts, policy):
    """[(English template, args)] describing what was replaced or skipped in one analyte."""
    out = []
    f = policy.bdl_factor
    if counts["bdl"]:
        out.append(("Assay %s: %d values below the detection limit replaced by %g x the limit.", (name, counts["bdl"], f)))
    if counts["negative_bdl"]:
        out.append(("Assay %s: %d negative values read as below the detection limit (replaced by %g x |value|).",
                    (name, counts["negative_bdl"], f)))
    if counts["adl"]:
        out.append(("Assay %s: %d values above the upper limit (>) used as the limit.", (name, counts["adl"])))
    if counts["bdl_nolimit"]:
        out.append(("Assay %s: %d values 'ND / BDL' without a limit skipped (set a default detection limit).",
                    (name, counts["bdl_nolimit"])))
    if counts["negative"]:
        out.append(("Assay %s: %d negative values skipped (they cannot be grades).", (name, counts["negative"])))
    if counts["invalid"]:
        out.append(("Assay %s: %d values that are not numbers skipped.", (name, counts["invalid"])))
    return out


# ================================================================ interval checks
def check_intervals(intervals, tol=1e-6, max_items=500):
    """Overlapping and missing (gap) intervals of a table.

    intervals: [(hole, from, to, ...)]. Returns {'overlaps': n, 'gaps': n, 'overlap_length', 'gap_length', 'holes',
    'rows': [(hole, kind, from, to, other_from, other_to)]} with kind 'overlap' / 'gap' and the interval pair it
    concerns (the earlier one is 'other'); rows are capped at max_items. A gap is a hole between the end of one
    interval and the start of the next one; the start of the first interval is not checked."""
    by = {}
    for item in intervals:
        by.setdefault(item[0], []).append((item[1], item[2]))
    rep = {"overlaps": 0, "gaps": 0, "overlap_length": 0.0, "gap_length": 0.0, "holes": 0, "rows": []}
    bad_holes = set()
    for hid in sorted(by, key=str):
        spans = sorted(by[hid])
        reach = spans[0][1]
        prev = spans[0]
        for f, t in spans[1:]:
            if f < reach - tol:
                rep["overlaps"] += 1
                rep["overlap_length"] += min(t, reach) - f
                bad_holes.add(hid)
                if len(rep["rows"]) < max_items:
                    rep["rows"].append((hid, "overlap", f, t, prev[0], prev[1]))
            elif f > reach + tol:
                rep["gaps"] += 1
                rep["gap_length"] += f - reach
                bad_holes.add(hid)
                if len(rep["rows"]) < max_items:
                    rep["rows"].append((hid, "gap", reach, f, prev[0], prev[1]))
            if t > reach:
                reach, prev = t, (f, t)
    rep["holes"] = len(bad_holes)
    return rep


def resolve_overlaps(intervals, mode, tol=1e-6):
    """Intervals [(hole, from, to, value)] without overlaps: 'keep' returns them unchanged, 'trim' moves the start of the
    later interval to the end of the earlier one (it disappears when nothing is left), 'drop' removes the later one.
    Returns (intervals, changed count); the result is sorted by hole and depth."""
    if mode not in OVERLAP_MODES:
        raise ValueError("Unknown mode for overlapping intervals: %r" % (mode,))
    if mode == "keep":
        return list(intervals), 0
    by = {}
    for item in intervals:
        by.setdefault(item[0], []).append(item)
    out, changed = [], 0
    for hid in sorted(by, key=str):
        reach = None
        for item in sorted(by[hid], key=lambda i: (i[1], i[2])):
            hid_, f, t = item[0], item[1], item[2]
            if reach is None or f >= reach - tol:
                out.append(item)
                reach = t if reach is None else max(reach, t)
                continue
            changed += 1
            if mode == "trim" and t - reach > tol:
                out.append((hid_, reach, t) + tuple(item[3:]))
                reach = t
    return out, changed
