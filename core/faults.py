"""Faults and tectonic blocks. Pure Python.

A fault is a surface that cuts the whole model: a triangulated surface (DXF / wireframe) or a map trace with a dip.
Beyond its edges it is extended with the nearest height, so faults that end inside the model are not represented.
The side the upward normal points to is the hanging wall (for a vertical fault: the dip-direction side).

Faults are listed YOUNGEST FIRST. A point is restored fault by fault: if it lies in the hanging wall of a fault with a
known offset, the slip is taken off before the next (older) fault is tested. An older fault surface is therefore
understood as it was before the younger faults moved (as observed in their footwalls).

Offset: `throw` = vertical displacement of the hanging wall (positive down = normal fault, negative = reverse) in the
mean dip direction, `strike_slip` = horizontal displacement (positive = right lateral). Without a known offset
(`offset_known` False) the blocks on the two sides are interpolated independently.

A stored fault is a dict (see make_fault); FaultSet turns a list of them into geometry."""
import json
import math

from .structural import normal as plane_normal

KINDS = ("trace", "surface")
MAX_FAULTS = 8
MAX_NAME = 80
MAX_TRACE_POINTS = 2000
MAX_TRIANGLES = 4000                # of one stored surface
MAX_SLIP_DIP = 10.0                 # below this dip (degrees) a throw does not define the slip
RASTER = 96                         # cells of the height raster of a surface fault


def make_fault(name, kind, points, triangles=None, dip=60.0, dipdir=90.0, throw=0.0, strike_slip=0.0,
               offset_known=True):
    """A validated fault; raises ValueError for bad input.

    kind 'trace': points = [(x, y, z)] along the fault, dip in degrees, dipdir = approximate dip azimuth (it selects
    the side the fault dips to; the exact direction is perpendicular to the trace).
    kind 'surface': points = vertices, triangles = [(i, j, k)]; dip and dipdir are taken from the surface."""
    if kind not in KINDS:
        raise ValueError("Unknown fault kind: %r" % (kind,))
    pts = []
    for p in points:
        if len(p) != 3 or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in p):
            raise ValueError("Fault points must be finite numbers (x, y, z).")
        pts.append([float(p[0]), float(p[1]), float(p[2])])
    values = (dip, dipdir, throw, strike_slip)
    if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in values):
        raise ValueError("Fault dip, dip direction and offsets must be finite numbers.")
    tris = []
    if kind == "trace":
        if not 2 <= len(pts) <= MAX_TRACE_POINTS:
            raise ValueError("A fault trace needs 2 to %d points." % MAX_TRACE_POINTS)
        if not 0.0 < dip <= 90.0:
            raise ValueError("The fault dip must be between 0 and 90 degrees.")
    else:
        for t in triangles or ():
            if len(t) != 3 or not all(isinstance(i, int) and 0 <= i < len(pts) for i in t):
                raise ValueError("The fault surface has invalid triangles.")
            tris.append([t[0], t[1], t[2]])
        if not tris:
            raise ValueError("A fault surface needs triangles (DXF 3DFACE / mesh).")
        if len(tris) > MAX_TRIANGLES:
            raise ValueError("The fault surface has more than %d triangles - simplify it." % MAX_TRIANGLES)
    return {"name": str(name)[:MAX_NAME] or "Fault", "kind": kind, "points": pts, "triangles": tris,
            "dip": float(dip), "dipdir": float(dipdir) % 360.0, "throw": float(throw),
            "strike_slip": float(strike_slip), "offset_known": bool(offset_known)}


def _stored(raw):
    """One stored fault, validated, or None when the entry is damaged."""
    try:
        return make_fault(raw["name"], raw["kind"], raw["points"], raw.get("triangles"), raw.get("dip", 60.0),
                          raw.get("dipdir", 90.0), raw.get("throw", 0.0), raw.get("strike_slip", 0.0),
                          raw.get("offset_known", True))
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def clean_faults(data):
    """Validated copy of stored faults (damaged entries are dropped)."""
    found = (_stored(raw) for raw in (data if isinstance(data, list) else ()))
    return [fault for fault in found if fault is not None][:MAX_FAULTS]


def dumps(faults):
    return json.dumps(faults, ensure_ascii=False, separators=(",", ":"))


def loads(text):
    if not text:
        return []
    try:
        return clean_faults(json.loads(text))
    except ValueError:
        return []


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(a):
    size = math.sqrt(_dot(a, a))
    if size < 1e-12:
        raise ValueError("The fault geometry is degenerate.")
    return (a[0] / size, a[1] / size, a[2] / size)


def _upward(n):
    """Normal turned upwards; a horizontal normal (vertical fault) towards east, then north."""
    flip = n[2] < -1e-6 or (abs(n[2]) <= 1e-6 and (n[0] < -1e-9 or (abs(n[0]) <= 1e-9 and n[1] < 0)))
    return (-n[0], -n[1], -n[2]) if flip else n


def mean_normal(points, triangles):
    """Mean plane normal of a surface: the principal axis of the area-weighted triangle normals (their orientation in
    the file does not matter)."""
    m = [[0.0] * 3 for _ in range(3)]
    for i, j, k in triangles:
        a, b, c = points[i], points[j], points[k]
        n = _cross([b[q] - a[q] for q in range(3)], [c[q] - a[q] for q in range(3)])
        size = math.sqrt(_dot(n, n))
        if size > 0:
            for r in range(3):
                for s in range(3):
                    m[r][s] += n[r] * n[s] / size
    best = max(range(3), key=lambda r: m[r][r])
    v = _unit((m[best][0], m[best][1], m[best][2]))
    for _ in range(60):                                                 # power iteration
        v = _unit((_dot(m[0], v), _dot(m[1], v), _dot(m[2], v)))
    return _upward(v)


class Fault:
    """Geometry of one stored fault: distance(p) > 0 in the hanging wall, and the slip vector of the hanging wall."""

    def __init__(self, data):
        self.data = data
        self.name = data["name"]
        self.offset_known = data["offset_known"]
        pts = data["points"]
        self.origin = tuple(sum(p[q] for p in pts) / len(pts) for q in range(3))
        if data["kind"] == "trace":
            self._frame_from_trace(data)
        else:
            self._frame(mean_normal(pts, data["triangles"]))
        self.dip = math.degrees(math.acos(max(-1.0, min(1.0, self.n[2]))))
        local = [self._local(p) for p in pts]
        if data["kind"] == "trace":
            self._build_profile(local)
        else:
            self._build_raster(local, data["triangles"])
        self.slip = self._slip(data["throw"], data["strike_slip"]) if self.offset_known else (0.0, 0.0, 0.0)

    # ------------------------------------------------------------ frame
    def _frame(self, n):
        self.n = n
        self.s = _unit(_cross((0.0, 0.0, 1.0), n)) if abs(n[2]) < 1.0 - 1e-9 else (1.0, 0.0, 0.0)
        d = _cross(n, self.s)
        if d[2] > 0:                       # d points down the dip
            d, self.s = (-d[0], -d[1], -d[2]), (-self.s[0], -self.s[1], -self.s[2])
        self.d = d

    def _frame_from_trace(self, data):
        pts = data["points"]
        ex, ey = pts[-1][0] - pts[0][0], pts[-1][1] - pts[0][1]
        if math.hypot(ex, ey) < 1e-9:
            raise ValueError("Fault %s: the trace starts and ends at the same place." % self.name)
        strike = math.degrees(math.atan2(ex, ey))
        want = math.radians(data["dipdir"])
        dipdir = strike + 90.0
        if math.sin(math.radians(dipdir)) * math.sin(want) + math.cos(math.radians(dipdir)) * math.cos(want) < 0:
            dipdir = strike - 90.0
        self._frame(plane_normal(data["dip"], dipdir % 360.0))
        if data["dip"] >= 90.0 - 1e-9:     # vertical: the chosen dip-direction side is the hanging wall
            a = math.radians(dipdir)
            self._frame((math.sin(a), math.cos(a), 0.0))

    def _local(self, p):
        r = (p[0] - self.origin[0], p[1] - self.origin[1], p[2] - self.origin[2])
        return _dot(r, self.s), _dot(r, self.d), _dot(r, self.n)

    def _slip(self, throw, strike_slip):
        slip = [0.0, 0.0, 0.0]
        if throw:
            sine = math.sin(math.radians(self.dip))
            if self.dip < MAX_SLIP_DIP:
                raise ValueError("Fault %s dips less than %d degrees: a throw does not define its offset - use "
                                 "independent blocks." % (self.name, MAX_SLIP_DIP))
            slip = [self.d[q] * throw / sine for q in range(3)]
        if strike_slip:
            # right lateral: seen from the footwall the hanging wall moves to the right (azimuth of the dip + 90)
            flat = _unit((self.n[0], self.n[1], 0.0)) if math.hypot(self.n[0], self.n[1]) > 1e-9 else (0.0, 1.0, 0.0)
            right = (flat[1], -flat[0], 0.0)
            slip = [slip[q] + right[q] * strike_slip for q in range(3)]
        return tuple(slip)

    # ------------------------------------------------------------ heights
    def _build_profile(self, local):
        """A trace is a cylindrical surface: the height over the mean plane depends only on the position along strike."""
        line = sorted((u, w) for u, _, w in local)
        forward = local[-1][0] >= local[0][0]
        ordered = [u for u, _, _ in local] if forward else [u for u, _, _ in reversed(local)]
        if any(b < a - 1e-6 for a, b in zip(ordered, ordered[1:], strict=False)):
            raise ValueError("Fault %s: the trace folds back on itself - split it into two faults." % self.name)
        self._profile_u = [u for u, _ in line]
        self._profile_w = [w for _, w in line]
        self._raster = None

    def _build_raster(self, local, triangles):
        steep = 0.0
        total = 0.0
        for i, j, k in triangles:
            a, b, c = local[i], local[j], local[k]
            n = _cross([b[q] - a[q] for q in range(3)], [c[q] - a[q] for q in range(3)])
            area = math.sqrt(_dot(n, n))
            total += area
            if area and abs(n[2]) / area < 0.2:
                steep += area
        if steep > 0.05 * total:
            raise ValueError("Fault %s: the surface folds too strongly over its mean plane - split it into parts."
                             % self.name)
        us, vs = [p[0] for p in local], [p[1] for p in local]
        u0, v0 = min(us), min(vs)
        du = max(max(us) - u0, 1e-9) / RASTER
        dv = max(max(vs) - v0, 1e-9) / RASTER
        grid = [None] * ((RASTER + 1) * (RASTER + 1))
        for tri in triangles:                               # rasterise every triangle
            (au, av, aw), (bu, bv, bw), (cu, cv, cw) = (local[t] for t in tri)
            det = (bv - cv) * (au - cu) + (cu - bu) * (av - cv)
            if abs(det) < 1e-12:
                continue
            for j in range(max(0, int((min(av, bv, cv) - v0) / dv)), min(RASTER, int((max(av, bv, cv) - v0) / dv) + 1) + 1):
                v = v0 + j * dv
                for i in range(max(0, int((min(au, bu, cu) - u0) / du)),
                               min(RASTER, int((max(au, bu, cu) - u0) / du) + 1) + 1):
                    u = u0 + i * du
                    l1 = ((bv - cv) * (u - cu) + (cu - bu) * (v - cv)) / det
                    l2 = ((cv - av) * (u - cu) + (au - cu) * (v - cv)) / det
                    if l1 >= -1e-9 and l2 >= -1e-9 and l1 + l2 <= 1.0 + 1e-9:
                        grid[j * (RASTER + 1) + i] = l1 * aw + l2 * bw + (1.0 - l1 - l2) * cw
        _fill_outwards(grid, RASTER + 1)
        self._raster = (grid, u0, v0, du, dv)

    def _height(self, u, v):
        if self._raster is None:
            us, ws = self._profile_u, self._profile_w
            if u <= us[0]:
                return ws[0]
            for k in range(1, len(us)):
                if u <= us[k]:
                    span = us[k] - us[k - 1]
                    return ws[k] if span <= 0 else ws[k - 1] + (ws[k] - ws[k - 1]) * (u - us[k - 1]) / span
            return ws[-1]
        grid, u0, v0, du, dv = self._raster
        x = min(max((u - u0) / du, 0.0), RASTER - 1e-9)
        y = min(max((v - v0) / dv, 0.0), RASTER - 1e-9)
        i, j = int(x), int(y)
        fx, fy = x - i, y - j
        a = j * (RASTER + 1) + i
        b = a + RASTER + 1
        return ((grid[a] * (1 - fx) + grid[a + 1] * fx) * (1 - fy)
                + (grid[b] * (1 - fx) + grid[b + 1] * fx) * fy)

    def distance(self, p):
        """Signed distance normal to the mean plane, positive in the hanging wall."""
        u, v, w = self._local(p)
        return w - self._height(u, v)


def _fill_outwards(grid, side):
    """Empty raster nodes (outside the surface) take the value of the nearest filled ones (ring by ring)."""
    front = [k for k, v in enumerate(grid) if v is not None]
    if not front:
        raise ValueError("The fault geometry is degenerate.")
    while front:
        found = {}
        for k in front:
            j, i = divmod(k, side)
            for di, dj in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                a, b = i + di, j + dj
                if 0 <= a < side and 0 <= b < side and grid[b * side + a] is None:
                    found.setdefault(b * side + a, []).append(grid[k])
        for k, values in found.items():
            grid[k] = sum(values) / len(values)
        front = list(found)


class FaultSet:
    """The faults of a model, youngest first. A tectonic block is a tuple of sides: +1 hanging wall, -1 footwall."""

    def __init__(self, faults):
        if len(faults) > MAX_FAULTS:
            raise ValueError("At most %d faults can be used." % MAX_FAULTS)
        self.faults = [Fault(f) for f in faults]

    def __len__(self):
        return len(self.faults)

    def locate(self, p):
        """(block, restored point) of a point."""
        block = []
        for f in self.faults:
            side = 1 if f.distance(p) >= 0 else -1
            if side > 0:
                p = (p[0] - f.slip[0], p[1] - f.slip[1], p[2] - f.slip[2])
            block.append(side)
        return tuple(block), p

    def near(self, p, margin):
        """[(block, restored point, signed distance into the block)] of every block that p is inside or less than
        `margin` outside of. The distance is positive inside the block."""
        found = [((), p, float("inf"))]
        for f in self.faults:
            nxt = []
            for block, q, inside in found:
                d = f.distance(q)
                if d > -margin:
                    moved = (q[0] - f.slip[0], q[1] - f.slip[1], q[2] - f.slip[2])
                    nxt.append((block + (1,), moved, min(inside, d)))
                if -d > -margin:
                    nxt.append((block + (-1,), q, min(inside, -d)))
            found = nxt
        return found

    def group(self, block):
        """Blocks that share their data: the sides of the faults with an unknown offset."""
        return tuple(side for side, f in zip(block, self.faults, strict=True) if not f.offset_known)

    def label(self, block):
        return " / ".join("%s %s" % (f.name, "HW" if side > 0 else "FW")
                          for side, f in zip(block, self.faults, strict=True))


def extruded(fault, depth_below, height_above):
    """(vertices, triangles) of a fault for the 3D view and the 2D sections: a trace is extruded down and up the dip; a
    surface is returned as it is."""
    data = fault.data
    if data["kind"] == "surface":
        return [tuple(p) for p in data["points"]], [tuple(t) for t in data["triangles"]]
    d = fault.d
    sine = max(-d[2], 0.2)
    up = [tuple(p[q] - d[q] * height_above / sine for q in range(3)) for p in data["points"]]
    down = [tuple(p[q] + d[q] * depth_below / sine for q in range(3)) for p in data["points"]]
    n = len(data["points"])
    tris = []
    for i in range(n - 1):
        tris += [(i, i + 1, n + i + 1), (i, n + i + 1, n + i)]
    return up + down, tris
