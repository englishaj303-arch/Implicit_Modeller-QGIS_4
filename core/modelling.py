"""Implicit geological modelling.

Method (indicator RBF, common in implicit modelling):
  * points along the holes carry a label (lithology / grade class),
  * for every interface a scalar field f(x,y,z) is solved (RBF, phi(r)=r + linear
    trend), where f>0 = "inside" and f<0 = "outside",
  * the isosurface f=0 (marching tetrahedra) is the boundary of the body,
  * stratigraphic model: cumulative indicators ordered from the youngest
    unit; body of unit k = {f_k > 0} ∩ {f_(k-1) <= 0},
  * everything is clipped from above by the topography and the grid is closed at its edges.
Faults and explicit contacts are not supported - see the README.
"""
import math

from . import accel
from .isosurface import marching_tetrahedra
from .rbf import RBFSystem
from .util import Cancelled

RESOLUTIONS = {
    "Coarse (fast)": (20, 180),
    "Medium": (32, 280),
    "Fine (slow)": (46, 380),
}


def limits(resolution):
    """(cells along the longest axis, max. control points). For a named resolution NumPy allows 3x
    more points; an explicitly given pair (cells, max_n) is used unchanged."""
    if not isinstance(resolution, str):
        return resolution
    cells, max_n = RESOLUTIONS[resolution]
    if accel.np_or_none() is not None:
        max_n *= 3
    return cells, max_n


def _unique(order):
    seen, out = set(), []
    for name in order:
        if name not in seen:
            seen.add(name)
            out.append(name)
    return out


def _sub(progress, a, b):
    if progress is None:
        return None
    return lambda f: progress(a + (b - a) * f)


class Grid:
    def __init__(self, bounds, cells, ztop=None, pad=0.06):
        xmin, xmax, ymin, ymax, zmin, zmax = bounds
        ex, ey = max(xmax - xmin, 1e-6), max(ymax - ymin, 1e-6)
        px, py = ex * pad, ey * pad
        zt = zmax if ztop is None else max(zmax, ztop)
        ez = max(zt - zmin, 1e-6)
        pz = ez * pad
        self.x0, self.y0, self.z0 = xmin - px, ymin - py, zmin - pz
        wx, wy, wz = ex + 2 * px, ey + 2 * py, ez + 2 * pz
        sxy = max(wx, wy) / cells
        self.nx = max(4, int(math.ceil(wx / sxy)) + 1)
        self.ny = max(4, int(math.ceil(wy / sxy)) + 1)
        self.nz = max(12, int(cells * 0.8))
        self.sx, self.sy, self.sz = wx / (self.nx - 1), wy / (self.ny - 1), wz / (self.nz - 1)
        self.scale = max(wx, wy, wz)
        self.cx, self.cy, self.cz = self.x0 + wx / 2, self.y0 + wy / 2, self.z0 + wz / 2

    def topo_heights(self, topo_fn):
        """Topography height in every grid column (computed only once per grid)."""
        if topo_fn is None:
            return None
        if getattr(self, "_topo_fn", None) != topo_fn:
            self._topo = [topo_fn(self.x0 + i * self.sx, self.y0 + j * self.sy)
                          for j in range(self.ny) for i in range(self.nx)]
            self._topo_fn = topo_fn
        return self._topo

    @property
    def size(self):
        return self.nx * self.ny * self.nz

    def norm(self, p):
        return ((p[0] - self.cx) / self.scale, (p[1] - self.cy) / self.scale, (p[2] - self.cz) / self.scale)


def thin_points(items, cell, max_n):
    """Thins points: at most one point per cell and label; enlarges the cell until the count is <= max_n."""
    for _ in range(60):
        seen, out = set(), []
        for p, tag in items:
            key = (int(p[0] // cell), int(p[1] // cell), int(p[2] // cell), tag)
            if key not in seen:
                seen.add(key)
                out.append((p, tag))
        if len(out) <= max_n:
            return out
        cell *= 1.25
    return out[:max_n]


def compute_fields(items, K, label_fn, grid, topo_fn, max_n, smoothing, progress=None, cancelled=None):
    """items: [((x,y,z), tag)]; label_fn(tag, k) -> ±1. Returns K flat fields F_k."""
    if len(items) < 4:
        raise ValueError("Not enough data for the model (fewer than 4 samples).")
    diag = math.sqrt((grid.nx * grid.sx) ** 2 + (grid.ny * grid.sy) ** 2 + (grid.nz * grid.sz) ** 2)
    # thinning is done by the label vector (not by the raw value) so the algorithm always terminates
    labelled = [(p, tuple(label_fn(tag, k) for k in range(K))) for p, tag in items]
    thinned = thin_points(labelled, diag / 60.0, max_n)
    pts = [grid.norm(p) for p, _ in thinned]
    cols = [[labs[k] for _, labs in thinned] for k in range(K)]
    system = RBFSystem(pts, cols, smoothing, _sub(progress, 0.0, 0.4), cancelled)
    nx, ny, nz = grid.nx, grid.ny, grid.nz
    heights = grid.topo_heights(topo_fn)
    F = [[-1.0] * grid.size for _ in range(K)]
    for k in range(nz):
        if cancelled and cancelled():
            raise Cancelled()
        z = grid.z0 + k * grid.sz
        zn = (z - grid.cz) / grid.scale
        idx, nodes = [], []
        for j in range(ny):
            y = grid.y0 + j * grid.sy
            yn = (y - grid.cy) / grid.scale
            for i in range(nx):
                if heights is not None and z > heights[j * nx + i] + grid.sz:
                    continue  # air above the topography - stays -1
                idx.append(i + nx * (j + ny * k))
                nodes.append(((grid.x0 + i * grid.sx - grid.cx) / grid.scale, yn, zn))
        if nodes:
            vals = system.evaluate_many(nodes)
            for c in range(K):
                col, vc = F[c], vals[c]
                for q, v in zip(idx, vc):
                    col[q] = v
        if progress:
            progress(0.4 + 0.5 * (k + 1) / nz)
    return F


def finalize(G, grid, topo_fn):
    """Clips by the topography and closes the grid edges; G is modified in place."""
    nx, ny, nz = grid.nx, grid.ny, grid.nz
    eps = 1e-6
    heights = grid.topo_heights(topo_fn)
    for k in range(nz):
        z = grid.z0 + k * grid.sz
        for j in range(ny):
            for i in range(nx):
                q = i + nx * (j + ny * k)
                v = G[q]
                if heights is not None:
                    v = min(v, heights[j * nx + i] - z)
                if i in (0, nx - 1) or j in (0, ny - 1) or k in (0, nz - 1):
                    v = min(v, -eps)
                G[q] = v
    return G


def extract(G, grid):
    return marching_tetrahedra(G, grid.nx, grid.ny, grid.nz,
                               (grid.x0, grid.y0, grid.z0), (grid.sx, grid.sy, grid.sz))


def make_topo_fn(topo, collars_z):
    """Upper clip of the model: the topography, otherwise a horizontal plane at the level of the highest collar."""
    if topo is not None:
        return topo.height_at
    zt = max(collars_z) if collars_z else None
    return (lambda x, y: zt) if zt is not None else None


def stratigraphic_fields(samples, order, bounds, topo_fn, ztop, resolution, smoothing,
                         progress=None, cancelled=None):
    """Returns (grid, [G_0..G_n-1]) - implicit fields of the unit bodies, youngest first."""
    if len(order) < 2:
        raise ValueError("The chronology must contain at least two units.")
    order = _unique(order)
    cells, max_n = limits(resolution)
    grid = Grid(bounds, cells, ztop)
    idx = {name: i for i, name in enumerate(order)}
    items = [(p, idx[lith]) for p, lith in samples if lith in idx]
    n = len(order)
    present = {t for _, t in items}
    if len(present) < 2:
        raise ValueError("The drillhole samples contain fewer than two units from the chronology.")
    F = compute_fields(items, n - 1, lambda tag, k: 1.0 if tag <= k else -1.0,
                       grid, topo_fn, max_n, smoothing, progress, cancelled)
    G = []
    for k in range(n):
        if k == 0:
            g = list(F[0])
        elif k == n - 1:
            g = [-v for v in F[n - 2]]
        else:
            g = [min(a, -b) for a, b in zip(F[k], F[k - 1])]
        G.append(g)
    return grid, G


def build_stratigraphic_model(samples, order, bounds, topo_fn, ztop, resolution="Medium", smoothing=1e-3,
                              progress=None, cancelled=None):
    """-> ([(unit, verts, tris)], warnings)"""
    if resolution not in RESOLUTIONS:
        resolution = "Medium"
    order = _unique(order)
    grid, G = stratigraphic_fields(samples, order, bounds, topo_fn, ztop, resolution, smoothing,
                                   _sub(progress, 0.0, 0.85), cancelled)
    out, warns = [], []
    for k, g in enumerate(G):
        if cancelled and cancelled():
            raise Cancelled()
        finalize(g, grid, topo_fn)
        v, t = extract(g, grid)
        if t:
            out.append((order[k], v, t))
        else:
            warns.append("Unit %s: the model is empty (not present in the data or too thin "
                         "for the selected resolution)" % order[k])
        if progress:
            progress(0.85 + 0.15 * (k + 1) / len(G))
    return out, warns


def build_indicator_bodies(items, thresholds_labels, bounds, topo_fn, ztop, resolution="Medium",
                           smoothing=1e-3, progress=None, cancelled=None):
    """General bodies: items [(p, tag)], thresholds_labels [(name, label_fn(tag)->±1)].
    Used for a single lithology as well as for grade shells."""
    if resolution not in RESOLUTIONS:
        resolution = "Medium"
    cells, max_n = limits(resolution)
    grid = Grid(bounds, cells, ztop)
    fns = [f for _, f in thresholds_labels]
    F = compute_fields(items, len(fns), lambda tag, k: fns[k](tag), grid, topo_fn, max_n, smoothing,
                       _sub(progress, 0.0, 0.85), cancelled)
    out, warns = [], []
    for (name, _), g in zip(thresholds_labels, F):
        if cancelled and cancelled():
            raise Cancelled()
        finalize(g, grid, topo_fn)
        v, t = extract(g, grid)
        if t:
            out.append((name, v, t))
        else:
            warns.append("%s: empty result" % name)
    if progress:
        progress(1.0)
    return out, warns


class StratigraphicClassifier:
    """Classifies arbitrary points into stratigraphic units using the same cumulative-indicator RBF as the model.

    Used by the block model to assign lithology to block centres without building a grid first."""

    def __init__(self, samples, order, bounds, resolution="Medium", smoothing=1e-3, progress=None, cancelled=None):
        self.order = _unique(order)
        if len(self.order) < 2:
            raise ValueError("The chronology must contain at least two units.")
        _, max_n = limits(resolution if resolution in RESOLUTIONS else "Medium")
        idx = {name: i for i, name in enumerate(self.order)}
        items = [(p, idx[lith]) for p, lith in samples if lith in idx]
        if len({t for _, t in items}) < 2:
            raise ValueError("The drillhole samples contain fewer than two units from the chronology.")
        xmin, xmax, ymin, ymax, zmin, zmax = bounds
        self.cx, self.cy, self.cz = (xmin + xmax) / 2, (ymin + ymax) / 2, (zmin + zmax) / 2
        self.scale = max(xmax - xmin, ymax - ymin, zmax - zmin, 1e-9) * 1.2
        k = len(self.order) - 1
        labelled = [(p, tuple(1.0 if t <= j else -1.0 for j in range(k))) for p, t in items]
        thinned = thin_points(labelled, self.scale / 60.0, max_n)
        pts = [self._norm(p) for p, _ in thinned]
        cols = [[labs[j] for _, labs in thinned] for j in range(k)]
        self.system = RBFSystem(pts, cols, smoothing, _sub(progress, 0.0, 1.0), cancelled)

    def _norm(self, p):
        return ((p[0] - self.cx) / self.scale, (p[1] - self.cy) / self.scale, (p[2] - self.cz) / self.scale)

    def classify(self, points, progress=None, cancelled=None, chunk=5000):
        """Unit name for every point: the youngest unit k whose cumulative field F_k is positive,
        otherwise the oldest unit."""
        out = []
        n = len(points)
        last = len(self.order) - 1
        for s in range(0, n, chunk):
            if cancelled and cancelled():
                raise Cancelled()
            part = [self._norm(p) for p in points[s:s + chunk]]
            vals = self.system.evaluate_many(part)
            for q in range(len(part)):
                unit = last
                for j in range(last):
                    if vals[j][q] > 0:
                        unit = j
                        break
                out.append(self.order[unit])
            if progress:
                progress(min(1.0, (s + chunk) / max(1, n)))
        return out
