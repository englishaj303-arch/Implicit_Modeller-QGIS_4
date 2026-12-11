"""Interpretation points and control lines drawn in 2D sections, used as extra control points of the implicit model.

The geologist clicks in a section: a *unit point* says "here is unit X", a *contact* (a point or a polyline) says
"here is the boundary between the upper unit A and the lower unit B". The clicks are converted to 3D (the section
knows where its trace is) and enter the RBF like drillhole samples - but they are never thinned away, so the surface is
forced through them (within the smoothing of the model). Pure Python.

An interpretation is a dict: {'id', 'kind': 'point' | 'contact', 'units': [unit] | [upper, lower], 'points':
[[x, y, z], ...], 'section': name}."""
import json
import math

KINDS = ("point", "contact")
MAX_POINTS_PER_ITEM = 500
MAX_ITEMS = 5000
MAX_UNIT = 80
MAX_LINE_POINTS = 300               # a control line is resampled to at most this many control points


def make_item(kind, units, points, section="", ident=0):
    """A validated interpretation; raises ValueError for bad input."""
    if kind not in KINDS:
        raise ValueError("Unknown interpretation kind: %r" % (kind,))
    units = [str(u) for u in units]
    if len(units) != (1 if kind == "point" else 2) or not all(units):
        raise ValueError("A unit point needs one unit, a contact the upper and the lower unit.")
    if kind == "contact" and units[0] == units[1]:
        raise ValueError("A contact needs two different units.")
    pts = []
    for p in points:
        if len(p) != 3 or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in p):
            raise ValueError("The interpretation points must be finite numbers (x, y, z).")
        pts.append([float(p[0]), float(p[1]), float(p[2])])
    if not pts or len(pts) > MAX_POINTS_PER_ITEM or (kind == "point" and len(pts) != 1):
        raise ValueError("A unit point has exactly one position, a contact 1 to %d." % MAX_POINTS_PER_ITEM)
    return {"id": int(ident), "kind": kind, "units": [u[:MAX_UNIT] for u in units], "points": pts,
            "section": str(section)[:MAX_UNIT]}


def clean_items(data):
    """Validated copy of stored interpretations (damaged entries are dropped, ids are made unique)."""
    out, used = [], set()
    if not isinstance(data, list):
        return out
    for raw in data:
        if len(out) >= MAX_ITEMS:
            break
        item = _try_item(raw)
        if item is None:
            continue
        ident = item["id"]
        while ident in used or ident <= 0:
            ident += 1
        used.add(ident)
        item["id"] = ident
        out.append(item)
    return out


def _try_item(raw):
    try:
        return make_item(raw["kind"], raw["units"], raw["points"], raw.get("section", ""), raw.get("id", 0))
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def dumps(items):
    return json.dumps(items, ensure_ascii=False, separators=(",", ":"))


def loads(text):
    if not text:
        return []
    try:
        return clean_items(json.loads(text))
    except ValueError:
        return []


def next_id(items):
    return max((i["id"] for i in items), default=0) + 1


# ---------------------------------------------------------------- labels for the implicit fields
def stratigraphic_labels(order, kind, units):
    """Values of the K = n - 1 cumulative indicators (+1 inside units 0..k, -1 outside) for a control point.

    A unit point is inside every indicator k >= its index. A contact between units a (upper = younger, smaller index)
    and b lies on the surface of every indicator k with a <= k < b (all of them when units between are absent), is
    outside the indicators below a and inside those from b. Returns None when a unit is not in the chronology."""
    idx = {name: i for i, name in enumerate(order)}
    if any(u not in idx for u in units):
        return None
    n = len(order)
    if kind == "point":
        t = idx[units[0]]
        return [1.0 if t <= k else -1.0 for k in range(n - 1)]
    a, b = sorted((idx[units[0]], idx[units[1]]))
    return [-1.0 if k < a else (0.0 if k < b else 1.0) for k in range(n - 1)]


def body_label(lith, kind, units):
    """Value of the single indicator of the body of the unit `lith` (+1 inside, 0 on its surface, -1 outside)."""
    if kind == "point":
        return 1.0 if units[0] == lith else -1.0
    return 0.0 if lith in units else -1.0


def resample_line(points, step, max_points=MAX_LINE_POINTS):
    """Points along a polyline: the vertices and extra points so that no gap is longer than `step`."""
    if len(points) < 2:
        return [tuple(p) for p in points]
    if not (step > 0 and math.isfinite(step)):
        raise ValueError("The spacing of the control points must be positive.")
    length = sum(math.dist(a, b) for a, b in zip(points, points[1:], strict=False))
    step = max(step, length / max(1, max_points - len(points)))        # never more than max_points
    out = [tuple(points[0])]
    for a, b in zip(points, points[1:], strict=False):
        d = math.dist(a, b)
        n = max(1, int(math.ceil(d / step)))
        for k in range(1, n + 1):
            t = k / float(n)
            out.append(tuple(a[i] + t * (b[i] - a[i]) for i in range(3)))
    return out


def control_points(items, label_fn, step):
    """[((x, y, z), labels)] for the model and the number of skipped interpretations.

    label_fn(kind, units) -> list of labels or None (unit not part of the model -> the item is skipped).
    Contact lines are resampled every `step` metres."""
    out, skipped = [], 0
    for it in items:
        labels = label_fn(it["kind"], it["units"])
        if labels is None:
            skipped += 1
            continue
        pts = resample_line(it["points"], step) if it["kind"] == "contact" else [tuple(p) for p in it["points"]]
        out.extend((p, list(labels)) for p in pts)
    return out, skipped


# ---------------------------------------------------------------- 2D view
def in_section(section, item, buffer):
    """The part of an interpretation that lies within `buffer` m of a section: [(u, z)] (empty when none)."""
    out = []
    for x, y, z in item["points"]:
        u, d = section.project(x, y)
        if d <= buffer:
            out.append((u, z))
    return out
