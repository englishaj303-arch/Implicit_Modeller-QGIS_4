"""Vein (tabular) bodies modelled by two surfaces: hanging wall and footwall. Pure Python.

The drillhole intercepts give a mean plane; in its (u, v) coordinates the hanging-wall and footwall contacts are two
height surfaces (thin-plate splines). A hole that crosses the plane without the vein pinches it out (zero thickness).
Between the intercepts (inside their outline) the vein is continuous; it reaches `extension` beyond the outline. The mesh is built from the two surfaces directly, so
a thin vein does not depend on the resolution of the 3D grid."""
import math

from .faults import _cross, _dot, _unit, _upward
from .util import Cancelled

MIN_INTERCEPTS = 3
MAX_POINTS = 300                # control points of one surface (dense system)
SMOOTHING = 1e-6
MERGE_GAP = 0.5                 # intervals of the vein in one hole closer than this are one intercept


def merged_intercept(intervals):
    """(from, to, number of separate pieces) of the vein intervals [(from, to)] of one hole: the thickest piece."""
    pieces = []
    for f, t in sorted(intervals):
        if pieces and f - pieces[-1][1] <= MERGE_GAP:
            pieces[-1][1] = max(pieces[-1][1], t)
        else:
            pieces.append([f, t])
    best = max(pieces, key=lambda p: p[1] - p[0])
    return best[0], best[1], len(pieces)


def _outline(points):
    """Convex hull of (u, v) points, counter-clockwise (monotone chain)."""
    pts = sorted(set(points))

    def half(seq):
        out = []
        for p in seq:
            while len(out) > 1 and ((out[-1][0] - out[-2][0]) * (p[1] - out[-2][1])
                                    - (out[-1][1] - out[-2][1]) * (p[0] - out[-2][0])) <= 0:
                out.pop()
            out.append(p)
        return out[:-1]

    return half(pts) + half(pts[::-1])


def _beyond(hull, u, v):
    """Distance of (u, v) outside the convex outline; 0 inside."""
    edges = list(zip(hull, hull[1:] + hull[:1], strict=True))
    if len(hull) > 2 and all((b[0] - a[0]) * (v - a[1]) - (b[1] - a[1]) * (u - a[0]) >= 0 for a, b in edges):
        return 0.0
    nearest = math.inf
    for a, b in edges:
        du, dv = b[0] - a[0], b[1] - a[1]
        size = du * du + dv * dv
        t = 0.0 if size == 0 else min(1.0, max(0.0, ((u - a[0]) * du + (v - a[1]) * dv) / size))
        nearest = min(nearest, math.hypot(u - a[0] - t * du, v - a[1] - t * dv))
    return nearest


def _jacobi(m):
    """Eigenvalues and eigenvectors (columns) of a symmetric 3 x 3 matrix."""
    a = [row[:] for row in m]
    v = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    for _ in range(50):
        p, q = max(((0, 1), (0, 2), (1, 2)), key=lambda ij: abs(a[ij[0]][ij[1]]))
        if abs(a[p][q]) <= 1e-14 * (abs(a[0][0]) + abs(a[1][1]) + abs(a[2][2]) + 1e-300):
            break
        theta = 0.5 * math.atan2(2.0 * a[p][q], a[q][q] - a[p][p])
        c, s = math.cos(theta), math.sin(theta)
        for k in range(3):
            a[k][p], a[k][q] = c * a[k][p] - s * a[k][q], s * a[k][p] + c * a[k][q]
        for k in range(3):
            a[p][k], a[q][k] = c * a[p][k] - s * a[q][k], s * a[p][k] + c * a[q][k]
        for k in range(3):
            v[k][p], v[k][q] = c * v[k][p] - s * v[k][q], s * v[k][p] + c * v[k][q]
    return [a[i][i] for i in range(3)], v


def mean_plane(points):
    """(origin, u, v, n) of the best-fit plane of the points; u along the strike, n upward."""
    count = len(points)
    origin = tuple(sum(p[i] for p in points) / count for i in range(3))
    m = [[sum((p[i] - origin[i]) * (p[j] - origin[j]) for p in points) for j in range(3)] for i in range(3)]
    values, vectors = _jacobi(m)
    small, middle, large = sorted(range(3), key=lambda i: values[i])
    if values[large] <= 0 or values[middle] <= 1e-4 * values[large]:
        raise ValueError("The intercepts lie on one line: a vein plane cannot be defined.")
    n = _upward(_unit(tuple(vectors[k][small] for k in range(3))))
    u = _unit(_cross((0.0, 0.0, 1.0), n)) if abs(n[2]) < 1.0 - 1e-9 else (1.0, 0.0, 0.0)
    return origin, u, _cross(n, u), n


class Spline2D:
    """Thin-plate spline w(u, v) with a linear trend."""

    def __init__(self, points):
        """points: [(u, v, w)], at least 3 not on one line; coincident (u, v) are averaged."""
        cells = {}
        for u, v, w in points:
            cells.setdefault((round(u, 6), round(v, 6)), []).append(w)
        pts = [(u, v, sum(ws) / len(ws)) for (u, v), ws in cells.items()]
        if len(pts) > MAX_POINTS:
            step = len(pts) / float(MAX_POINTS)
            pts = [pts[int(i * step)] for i in range(MAX_POINTS)]
        self.scale = max(max(abs(p[0]) for p in pts), max(abs(p[1]) for p in pts), 1e-9)
        self.points = [(p[0] / self.scale, p[1] / self.scale) for p in pts]
        n = len(pts)
        rows = []
        for i, a in enumerate(self.points):
            row = [_tps(a, b) for b in self.points]
            row[i] += SMOOTHING
            rows.append(row + [1.0, a[0], a[1], pts[i][2]])
        for q in range(3):
            rows.append([1.0 if q == 0 else p[q - 1] for p in self.points] + [0.0] * 4)
        solution = _solve(rows)
        self.weights, self.poly = solution[:n], solution[n:]

    def __call__(self, u, v):
        a = (u / self.scale, v / self.scale)
        return (sum(w * _tps(a, b) for w, b in zip(self.weights, self.points, strict=True))
                + self.poly[0] + self.poly[1] * a[0] + self.poly[2] * a[1])


def _tps(a, b):
    r2 = (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2
    return 0.5 * r2 * math.log(r2) if r2 > 0 else 0.0


def _solve(rows):
    """Gaussian elimination with partial pivoting of an augmented matrix."""
    size = len(rows)
    for c in range(size):
        sizes = [abs(row[c]) for row in rows[c:]]
        pivot = c + sizes.index(max(sizes))
        if abs(rows[pivot][c]) < 1e-12:
            raise ValueError("The intercepts lie on one line: a vein plane cannot be defined.")
        rows[c], rows[pivot] = rows[pivot], rows[c]
        head = rows[c]
        for r in range(c + 1, size):
            factor = rows[r][c] / head[c]
            if factor:
                rows[r] = [x - factor * y for x, y in zip(rows[r], head, strict=True)]
    out = [0.0] * size
    for r in range(size - 1, -1, -1):
        out[r] = (rows[r][size] - sum(rows[r][k] * out[k] for k in range(r + 1, size))) / rows[r][r]
    return out


class Vein:
    """intercepts: [(top point, bottom point)] of the vein in the holes (world coordinates); barren: polylines of the
    holes without it; extension: reach beyond the nearest intercept (0 = from the hole spacing)."""

    def __init__(self, intercepts, barren=(), extension=0.0, cells=80, cancelled=None):
        if len(intercepts) < MIN_INTERCEPTS:
            raise ValueError("A vein needs intercepts in at least %d holes." % MIN_INTERCEPTS)
        mids = [tuple((a[i] + b[i]) / 2.0 for i in range(3)) for a, b in intercepts]
        self.origin, self.u, self.v, self.n = mean_plane(mids)
        centres = [self.local(p)[:2] for p in mids]
        if extension > 0:
            self.extension = float(extension)
        else:
            nearest = sorted(min(math.dist(a, b) for j, b in enumerate(centres) if j != i)
                             for i, a in enumerate(centres))
            self.extension = 0.75 * nearest[len(nearest) // 2]
        hanging, foot = [], []
        for a, b in intercepts:
            first, second = self.local(a), self.local(b)
            top, bottom = (first, second) if first[2] >= second[2] else (second, first)
            hanging.append(top)
            foot.append(bottom)
        self.pinched = 0
        middle = Spline2D([self.local(p) for p in mids])
        for path in barren:
            if cancelled and cancelled():
                raise Cancelled()
            crossing = self._crossing(path, middle)
            if crossing and min(math.dist(crossing[:2], c) for c in centres) <= 2.0 * self.extension:
                hanging.append(crossing)
                foot.append(crossing)
                self.pinched += 1
        self._raster(Spline2D(hanging), Spline2D(foot), centres, cells, cancelled)

    def local(self, p):
        r = (p[0] - self.origin[0], p[1] - self.origin[1], p[2] - self.origin[2])
        return _dot(r, self.u), _dot(r, self.v), _dot(r, self.n)

    def world(self, u, v, w):
        return tuple(self.origin[i] + u * self.u[i] + v * self.v[i] + w * self.n[i] for i in range(3))

    def _crossing(self, path, middle):
        previous = None
        for p in path:
            u, v, w = self.local(p)
            gap = w - middle(u, v)
            if previous and (gap <= 0) != (previous[3] <= 0):
                t = previous[3] / (previous[3] - gap)
                cu, cv = previous[0] + t * (u - previous[0]), previous[1] + t * (v - previous[1])
                return cu, cv, middle(cu, cv)
            previous = (u, v, w, gap)
        return None

    def _raster(self, top, bottom, centres, cells, cancelled):
        pad = 1.05 * self.extension
        self.u0 = min(c[0] for c in centres) - pad
        self.v0 = min(c[1] for c in centres) - pad
        wide = max(c[0] for c in centres) + pad - self.u0
        high = max(c[1] for c in centres) + pad - self.v0
        self.cell = max(wide, high) / cells
        self.nu, self.nv = int(math.ceil(wide / self.cell)) + 1, int(math.ceil(high / self.cell)) + 1
        hull = _outline(centres)
        self.nodes = []                             # (hanging wall, footwall, distance beyond the intercepts)
        for j in range(self.nv):
            if cancelled and cancelled():
                raise Cancelled()
            v = self.v0 + j * self.cell
            for i in range(self.nu):
                u = self.u0 + i * self.cell
                d = _beyond(hull, u, v)
                self.nodes.append((top(u, v), bottom(u, v), d))

    def value(self, p):
        """Positive inside the vein: the least of the distances to the hanging wall, the footwall and the reach."""
        u, v, w = self.local(p)
        x, y = (u - self.u0) / self.cell, (v - self.v0) / self.cell
        if not (0 <= x < self.nu - 1 and 0 <= y < self.nv - 1):
            return -self.extension
        i, j = int(x), int(y)
        fx, fy = x - i, y - j
        a = j * self.nu + i
        corners = (self.nodes[a], self.nodes[a + 1], self.nodes[a + self.nu], self.nodes[a + self.nu + 1])
        weights = ((1 - fx) * (1 - fy), fx * (1 - fy), (1 - fx) * fy, fx * fy)
        top, bottom, d = (sum(c[k] * f for c, f in zip(corners, weights, strict=True)) for k in range(3))
        return min(top - w, w - bottom, self.extension - d)

    def midpoints(self):
        """World points half way between the walls at the raster nodes (where the clip values of mesh() belong)."""
        return [self.world(self.u0 + (k % self.nu) * self.cell, self.v0 + (k // self.nu) * self.cell,
                           (top + bottom) / 2.0) for k, (top, bottom, _d) in enumerate(self.nodes)]

    def mesh(self, clip=None, shift=(0.0, 0.0, 0.0)):
        """(vertices, triangles) of the closed body: hanging wall, footwall and the sides. clip: one value per raster
        node (positive = keep, e.g. below the topography), in metres; shift is added to every vertex."""
        nu = self.nu
        keep = []
        for k, (top, bottom, d) in enumerate(self.nodes):
            g = min(top - bottom, self.extension - d)
            if clip is not None:
                g = min(g, clip[k])
            keep.append(g if g > 1e-9 else min(g, -1e-9))
        local, cache, faces = [], {}, []

        def node(k):
            if k not in cache:
                top, bottom, _d = self.nodes[k]
                cache[k] = len(local)
                local.append((self.u0 + (k % nu) * self.cell, self.v0 + (k // nu) * self.cell, top, bottom))
            return cache[k]

        def cut(a, b):
            key = (a, b) if a < b else (b, a)
            if key not in cache:
                a, b = key
                t = min(0.999, max(0.001, keep[a] / (keep[a] - keep[b])))
                pa = (a % nu, a // nu) + self.nodes[a][:2]
                pb = (b % nu, b // nu) + self.nodes[b][:2]
                u, v, top, bottom = (x + t * (y - x) for x, y in zip(pa, pb, strict=True))
                cache[key] = len(local)
                local.append((self.u0 + u * self.cell, self.v0 + v * self.cell, top, bottom))
            return cache[key]

        for j in range(self.nv - 1):
            for i in range(nu - 1):
                a = j * nu + i
                for tri in ((a, a + 1, a + nu + 1), (a, a + nu + 1, a + nu)):
                    poly = []
                    for q in range(3):
                        here, after = tri[q], tri[(q + 1) % 3]
                        if keep[here] > 0:
                            poly.append(node(here))
                        if (keep[here] > 0) != (keep[after] > 0):
                            poly.append(cut(here, after))
                    faces.extend((poly[0], poly[q], poly[q + 1]) for q in range(1, len(poly) - 1))
        verts, upper, lower = [], [], []
        flat = 1e-6 * self.cell
        for u, v, top, bottom in local:
            top = max(top, bottom)
            upper.append(len(verts))
            verts.append(self.world(u, v, top))
            if top - bottom <= flat:
                lower.append(upper[-1])
            else:
                lower.append(len(verts))
                verts.append(self.world(u, v, bottom))
        faces = [f for f in faces if any(upper[i] != lower[i] for i in f)]
        edges = {}
        for f in faces:
            for q in range(3):
                edges[(f[q], f[(q + 1) % 3])] = True
        tris = []
        for a, b, c in faces:
            tris.append((upper[a], upper[b], upper[c]))
            tris.append((lower[a], lower[c], lower[b]))
        for a, b in edges:
            if (b, a) not in edges:                                     # outline of the body
                tris.append((upper[b], upper[a], lower[a]))
                tris.append((upper[b], lower[a], lower[b]))
        tris = [t for t in tris if len(set(t)) == 3]
        return [tuple(p[i] + shift[i] for i in range(3)) for p in verts], tris
