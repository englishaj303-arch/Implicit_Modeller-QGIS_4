"""Implicit geological modelling.

Method (indicator RBF, common in implicit modelling):
  * points along the holes carry a label (lithology / grade class),
  * for every interface a scalar field f(x,y,z) is solved (RBF, phi(r)=r + linear
    trend), where f>0 = "inside" and f<0 = "outside",
  * the isosurface f=0 (marching tetrahedra) is the boundary of the body,
  * stratigraphic model: cumulative indicators ordered from the youngest
    unit; body of unit k = {f_k > 0} ∩ {f_(k-1) <= 0},
  * everything is clipped from above by the topography and the grid is closed at its edges.
The geologist can add interpretation points and contact lines (core/interpretation.py), drawn in 2D sections, as extra
control points. Measured bedding orientations (core/structural.py) become gradient conditions of the RBF, so that the
surfaces follow the dip.
Faults (core/faults.py, youngest first) split the space into tectonic blocks: data and grid nodes are restored by the
known offsets (blocks with an unknown offset are interpolated from their own data) and each block's field is cut by the
fault surfaces, so that bodies end exactly on the faults.
"""
import math

from . import accel
from . import faults as faultlib
from . import interpretation, meshquery, structural
from .isosurface import marching_tetrahedra, smooth_mesh, tidy_mesh
from .rbf import make_rbf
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
    step = -(-len(out) // max_n)                    # still too many (more labels than max_n): an even stride, not the head
    return out[::step]


LARGE_FACTOR = 6                   # with the partition of unity RBF this many times more control points are kept
RBF_MODES = ("auto", "global", "local")


def thin_for_rbf(labelled, diag, max_n, rbf_mode, n_extra):
    """Thins the labelled data for the RBF. 'global' keeps the old limit (one dense system); 'auto' and 'local' keep
    many more points (a finer cell, a much higher limit) because the partition of unity RBF does not need them thinned."""
    if rbf_mode not in RBF_MODES:
        raise ValueError("Unknown RBF mode: %r (allowed: %s)" % (rbf_mode, ", ".join(RBF_MODES)))
    if rbf_mode == "global":
        return thin_points(labelled, diag / 60.0, max(8, max_n - n_extra))
    return thin_points(labelled, diag / 120.0, max(8, max_n * LARGE_FACTOR - n_extra))


def merge_controls(thinned, extra, scale):
    """Adds the user's control points to the thinned data. They are never thinned away; data points that coincide
    with one of them are dropped (the interpretation wins), and the data thinning keeps room for them."""
    if not extra:
        return thinned
    tol = 1e-6 * scale
    keys = {(round(p[0] / tol), round(p[1] / tol), round(p[2] / tol)) for p, _ in extra}
    kept = [(p, labs) for p, labs in thinned
            if (round(p[0] / tol), round(p[1] / tol), round(p[2] / tol)) not in keys]
    return kept + [(tuple(p), tuple(labs)) for p, labs in extra]


def gradient_conditions(structures, norm):
    """[(normalised point, direction)] of the measurements for make_rbf, or None without structural data.

    The normalisation must scale x, y and z equally, so that the angles are preserved."""
    if not structures:
        return None
    return [(norm(m.point), t) for m in structures for t in structural.tangents(m.dip, m.dipdir)]


def compute_fields(items, K, label_fn, grid, topo_fn, max_n, smoothing, progress=None, cancelled=None, extra=None,
                   rbf_mode="auto", structures=None, structure_weight=1.0):
    """items: [((x,y,z), tag)]; label_fn(tag, k) -> ±1. Returns K flat fields F_k.

    extra: [((x,y,z), [K labels])] control points from the interpretation (labels may be 0 = on the surface); they are
    added after the thinning of the data. structures: [structural.Measurement] (see gradient_conditions)."""
    extra = extra or []
    if len(items) + len(extra) < 4:
        raise ValueError("Not enough data for the model (fewer than 4 samples).")
    diag = math.sqrt((grid.nx * grid.sx) ** 2 + (grid.ny * grid.sy) ** 2 + (grid.nz * grid.sz) ** 2)
    # thinning is done by the label vector (not by the raw value) so the algorithm always terminates
    labelled = [(p, tuple(label_fn(tag, k) for k in range(K))) for p, tag in items]
    thinned = thin_for_rbf(labelled, diag, max_n, rbf_mode, len(extra))
    thinned = merge_controls(thinned, extra, grid.scale)
    pts = [grid.norm(p) for p, _ in thinned]
    cols = [[labs[k] for _, labs in thinned] for k in range(K)]
    system = make_rbf(pts, cols, smoothing, _sub(progress, 0.0, 0.4), cancelled, rbf_mode,
                      gradient_conditions(structures, grid.norm), structure_weight)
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
                for q, v in zip(idx, vc, strict=False):
                    col[q] = v
        if progress:
            progress(0.4 + 0.5 * (k + 1) / nz)
    return F


FAULT_MARGIN = 2.0                  # grid cells: how far beyond its faults the field of a block is computed
FAULT_EPS = 1e-6


class FaultedInterpolant:
    """The RBF fields of a faulted model: one per group of blocks that share data (see faults.FaultSet.group)."""

    def __init__(self, fault_set, items, K, label_fn, norm, unit, scale, max_n, smoothing, progress=None,
                 cancelled=None, extra=None, rbf_mode="auto", structures=None, structure_weight=1.0, warns=None):
        """items: [((x, y, z), tag)]; norm(p): equal scaling of x, y, z; unit: thinning length; scale: model size."""
        self.faults, self.norm, self.K = fault_set, norm, K
        warns = [] if warns is None else warns
        data, controls, measured = {}, {}, {}
        for p, tag in items:
            block, q = fault_set.locate(p)
            data.setdefault(fault_set.group(block), []).append((q, tuple(label_fn(tag, k) for k in range(K))))
        for p, labs in extra or ():
            block, q = fault_set.locate(p)
            controls.setdefault(fault_set.group(block), []).append((q, tuple(labs)))
        for m in structures or ():
            block, q = fault_set.locate(m.point)
            measured.setdefault(fault_set.group(block), []).append(
                structural.Measurement(q[0], q[1], q[2], m.dip, m.dipdir, m.source))
        if not data:
            raise ValueError("Not enough data for the model (fewer than 4 samples).")
        self.systems, self.points = {}, {}
        everything = [row for rows in data.values() for row in rows]
        for done, (group, rows) in enumerate(sorted(data.items())):
            if cancelled and cancelled():
                raise Cancelled()
            own = controls.get(group, [])
            thinned = thin_for_rbf(rows, unit, max_n, rbf_mode, len(own))
            thinned = merge_controls(thinned, own, scale)
            self.points[group] = thinned
            step = _sub(progress, done / len(data), (done + 1) / len(data))
            if len({labs for _, labs in thinned}) == 1:              # one unit only: a constant field
                self.systems[group] = None
                continue
            pts = [norm(p) for p, _ in thinned]
            cols = [[labs[k] for _, labs in thinned] for k in range(K)]
            try:
                self.systems[group] = make_rbf(pts, cols, smoothing, step, cancelled, rbf_mode,
                                               gradient_conditions(measured.get(group), norm), structure_weight)
            except ValueError:
                self.systems[group] = None
                warns.append("A tectonic block has too little data for an implicit field: the nearest sample is used.")
        self.everything = everything
        self.warns = warns
        self.spare_cell = scale / 60.0              # thinning cell for a block that has no data of its own

    def _ensure(self, group):
        """A block without any data takes the (restored) data of all blocks."""
        if group not in self.points:
            self.warns.append("A tectonic block has no data: it is filled from the data of the other blocks.")
            K = self.K
            thinned = thin_points(self.everything, max(1e-9, self.spare_cell), 600)
            self.points[group] = thinned
            cols = [[labs[k] for _, labs in thinned] for k in range(K)]
            try:
                self.systems[group] = make_rbf([self.norm(p) for p, _ in thinned], cols, 1e-3)
            except ValueError:
                self.systems[group] = None

    def values(self, group, points):
        """K lists of field values at restored points."""
        self._ensure(group)
        system = self.systems[group]
        if system is not None:
            return system.evaluate_many([self.norm(p) for p in points])
        rows = self.points[group]
        near = [min(rows, key=lambda r: math.dist(r[0], p))[1] for p in points]
        return [[labs[k] for labs in near] for k in range(self.K)]


def faulted_fields(model, derive, grid, topo_fn, progress=None, cancelled=None):
    """M flat fields of a faulted model on the grid. derive(values of the K indicators) -> the M body values.

    Every block that a node belongs to (or nearly) gives min(body value, distance into the block in grid cells), and
    the body takes the largest of them."""
    nx, ny, nz = grid.nx, grid.ny, grid.nz
    heights = grid.topo_heights(topo_fn)
    margin = FAULT_MARGIN * max(grid.sx, grid.sy, grid.sz)
    cell = min(grid.sx, grid.sy, grid.sz)
    M = len(derive([0.0] * model.K))
    G = [[-1.0] * grid.size for _ in range(M)]
    for k in range(nz):
        if cancelled and cancelled():
            raise Cancelled()
        z = grid.z0 + k * grid.sz
        todo = {}                                           # group -> [(node, restored point, distance)]
        for j in range(ny):
            y = grid.y0 + j * grid.sy
            for i in range(nx):
                if heights is not None and z > heights[j * nx + i] + grid.sz:
                    continue
                node = i + nx * (j + ny * k)
                for block, q, inside in model.faults.near((grid.x0 + i * grid.sx, y, z), margin):
                    todo.setdefault(model.faults.group(block), []).append((node, q, inside))
        best = {}
        for group, rows in todo.items():
            vals = model.values(group, [q for _, q, _ in rows])
            for r, (node, _q, inside) in enumerate(rows):
                body = derive([vals[c][r] for c in range(model.K)])
                side = inside / cell + FAULT_EPS
                cut = [min(v, side) for v in body]
                old = best.get(node)
                best[node] = cut if old is None else [max(a, b) for a, b in zip(old, cut, strict=True)]
        for node, values in best.items():
            for m in range(M):
                G[m][node] = values[m]
        if progress:
            progress((k + 1) / nz)
    return G


def _stratigraphic_values(F):
    """Body values of the n units from the K = n - 1 cumulative indicators (youngest first)."""
    return [F[0]] + [min(F[k], -F[k - 1]) for k in range(1, len(F))] + [-F[-1]]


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


MESH_SMOOTHING = {"None": 0, "Light": 4, "Medium": 12, "Strong": 30}      # Taubin iterations


def extract(G, grid, smooth_iterations=0):
    """Isosurface of a field as a clean, consistently oriented mesh; optionally smoothed (volume preserving, no
    vertex moves further than half a grid cell)."""
    spacing = (grid.sx, grid.sy, grid.sz)
    v, t = marching_tetrahedra(G, grid.nx, grid.ny, grid.nz, (grid.x0, grid.y0, grid.z0), spacing)
    if not t:
        return v, t
    v, t = tidy_mesh(v, t, spacing)
    if smooth_iterations > 0 and t:
        v, _info = smooth_mesh(v, t, smooth_iterations, max_move=0.5 * min(spacing))
    return v, t


def make_topo_fn(topo, collars_z):
    """Upper clip of the model: the topography, otherwise a horizontal plane at the level of the highest collar."""
    if topo is not None:
        return topo.height_at
    zt = max(collars_z) if collars_z else None
    return (lambda x, y: zt) if zt is not None else None


def stratigraphic_fields(samples, order, bounds, topo_fn, ztop, resolution, smoothing,
                         progress=None, cancelled=None, controls=None, rbf_mode="auto", structures=None,
                         structure_weight=1.0, faults=None, warns=None):
    """Returns (grid, [G_0..G_n-1]) - implicit fields of the unit bodies, youngest first.

    controls: interpretation items (see core/interpretation.py) used as extra control points. faults: stored faults,
    youngest first (core/faults.py); warns receives the warnings of the tectonic blocks."""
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
    extra = _controls_for_order(controls_with_step(controls, bounds), order)
    if faults:
        diag = math.sqrt((grid.nx * grid.sx) ** 2 + (grid.ny * grid.sy) ** 2 + (grid.nz * grid.sz) ** 2)
        model = FaultedInterpolant(faultlib.FaultSet(faults), items, n - 1, lambda tag, k: 1.0 if tag <= k else -1.0,
                                   grid.norm, diag, grid.scale, max_n, smoothing, _sub(progress, 0.0, 0.4), cancelled,
                                   extra, rbf_mode, structures, structure_weight, warns)
        return grid, faulted_fields(model, _stratigraphic_values, grid, topo_fn, _sub(progress, 0.4, 0.9), cancelled)
    F = compute_fields(items, n - 1, lambda tag, k: 1.0 if tag <= k else -1.0,
                       grid, topo_fn, max_n, smoothing, progress, cancelled, extra, rbf_mode, structures,
                       structure_weight)
    G = []
    for k in range(n):
        if k == 0:
            g = list(F[0])
        elif k == n - 1:
            g = [-v for v in F[n - 2]]
        else:
            g = [min(a, -b) for a, b in zip(F[k], F[k - 1], strict=False)]
        G.append(g)
    return grid, G


def controls_with_step(controls, bounds):
    """The interpretation items resampled for a model of the given extent (control lines every 1/80 of its size).

    Returned in the form stratigraphic_fields takes: the original items, the step is chosen there from the bounds."""
    if not controls:
        return None
    xmin, xmax, ymin, ymax, zmin, zmax = bounds
    step = max(xmax - xmin, ymax - ymin, zmax - zmin, 1e-9) / 80.0
    return [dict(it, _step=step) for it in controls]


def _controls_for_order(controls, order, step=None):
    """Control points [(xyz, labels)] of the interpretation for a chronology (items with unknown units are left out)."""
    if not controls:
        return []
    out = []
    for it in controls:
        pts, _skipped = interpretation.control_points(
            [it], lambda kind, units: interpretation.stratigraphic_labels(order, kind, units),
            step or it.get("_step", 1.0))
        out.extend(pts)
    return out


def build_stratigraphic_model(samples, order, bounds, topo_fn, ztop, resolution="Medium", smoothing=1e-3,
                              progress=None, cancelled=None, mesh_smooth=0, controls=None, rbf_mode="auto",
                              structures=None, structure_weight=1.0, faults=None):
    """-> ([(unit, verts, tris)], warnings). controls: interpretation items used as extra control points."""
    if not isinstance(resolution, tuple) and resolution not in RESOLUTIONS:
        resolution = "Medium"
    order = _unique(order)
    fault_warns = []
    grid, G = stratigraphic_fields(samples, order, bounds, topo_fn, ztop, resolution, smoothing,
                                   _sub(progress, 0.0, 0.85), cancelled, controls, rbf_mode, structures,
                                   structure_weight, faults, fault_warns)
    out, warns = [], list(dict.fromkeys(fault_warns))
    for k, g in enumerate(G):
        if cancelled and cancelled():
            raise Cancelled()
        finalize(g, grid, topo_fn)
        v, t = extract(g, grid, mesh_smooth)
        if t:
            out.append((order[k], v, t))
        else:
            warns.append("Unit %s: the model is empty (not present in the data or too thin "
                         "for the selected resolution)" % order[k])
        if progress:
            progress(0.85 + 0.15 * (k + 1) / len(G))
    return out, warns


def build_indicator_bodies(items, thresholds_labels, bounds, topo_fn, ztop, resolution="Medium",
                           smoothing=1e-3, progress=None, cancelled=None, mesh_smooth=0, extra=None,
                           rbf_mode="auto", structures=None, structure_weight=1.0, faults=None):
    """General bodies: items [(p, tag)], thresholds_labels [(name, label_fn(tag)->±1)].
    Used for a single lithology as well as for grade shells. extra: [((x,y,z), [label per body])] control points."""
    if not isinstance(resolution, tuple) and resolution not in RESOLUTIONS:
        resolution = "Medium"
    cells, max_n = limits(resolution)
    grid = Grid(bounds, cells, ztop)
    fns = [f for _, f in thresholds_labels]
    warns = []
    if faults:
        diag = math.sqrt((grid.nx * grid.sx) ** 2 + (grid.ny * grid.sy) ** 2 + (grid.nz * grid.sz) ** 2)
        model = FaultedInterpolant(faultlib.FaultSet(faults), items, len(fns), lambda tag, k: fns[k](tag), grid.norm,
                                   diag, grid.scale, max_n, smoothing, _sub(progress, 0.0, 0.4), cancelled, extra,
                                   rbf_mode, structures, structure_weight, warns)
        F = faulted_fields(model, list, grid, topo_fn, _sub(progress, 0.4, 0.85), cancelled)
        warns = list(dict.fromkeys(warns))
    else:
        F = compute_fields(items, len(fns), lambda tag, k: fns[k](tag), grid, topo_fn, max_n, smoothing,
                           _sub(progress, 0.0, 0.85), cancelled, extra, rbf_mode, structures, structure_weight)
    out = []
    for (name, _), g in zip(thresholds_labels, F, strict=False):
        if cancelled and cancelled():
            raise Cancelled()
        finalize(g, grid, topo_fn)
        v, t = extract(g, grid, mesh_smooth)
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

    def __init__(self, samples, order, bounds, resolution="Medium", smoothing=1e-3, progress=None, cancelled=None,
                 controls=None, rbf_mode="auto", structures=None, structure_weight=1.0, faults=None):
        self.order = _unique(order)
        if len(self.order) < 2:
            raise ValueError("The chronology must contain at least two units.")
        _, max_n = limits(resolution if isinstance(resolution, tuple) or resolution in RESOLUTIONS else "Medium")
        idx = {name: i for i, name in enumerate(self.order)}
        items = [(p, idx[lith]) for p, lith in samples if lith in idx]
        if len({t for _, t in items}) < 2:
            raise ValueError("The drillhole samples contain fewer than two units from the chronology.")
        xmin, xmax, ymin, ymax, zmin, zmax = bounds
        self.cx, self.cy, self.cz = (xmin + xmax) / 2, (ymin + ymax) / 2, (zmin + zmax) / 2
        self.scale = max(xmax - xmin, ymax - ymin, zmax - zmin, 1e-9) * 1.2
        k = len(self.order) - 1
        self.warns, self.blocks, self.faulted = [], [], None
        if faults:
            self.faulted = FaultedInterpolant(
                faultlib.FaultSet(faults), items, k, lambda t, j: 1.0 if t <= j else -1.0, self._norm, self.scale,
                self.scale, max_n, smoothing, _sub(progress, 0.0, 1.0), cancelled,
                _controls_for_order(controls_with_step(controls, bounds), self.order), rbf_mode, structures,
                structure_weight, self.warns)
            return
        labelled = [(p, tuple(1.0 if t <= j else -1.0 for j in range(k))) for p, t in items]
        extra = _controls_for_order(controls_with_step(controls, bounds), self.order)
        thinned = thin_for_rbf(labelled, self.scale, max_n, rbf_mode, len(extra))
        thinned = merge_controls(thinned, extra, self.scale)
        pts = [self._norm(p) for p, _ in thinned]
        cols = [[labs[j] for _, labs in thinned] for j in range(k)]
        self.system = make_rbf(pts, cols, smoothing, _sub(progress, 0.0, 1.0), cancelled, rbf_mode,
                               gradient_conditions(structures, self._norm), structure_weight)

    def _norm(self, p):
        return ((p[0] - self.cx) / self.scale, (p[1] - self.cy) / self.scale, (p[2] - self.cz) / self.scale)

    def _faulted_values(self, points):
        """K lists of values at points of a faulted model; appends the tectonic block of every point to self.blocks."""
        fault_set = self.faulted.faults
        vals = [[0.0] * len(points) for _ in range(self.faulted.K)]
        groups = {}
        for q, p in enumerate(points):
            block, restored = fault_set.locate(p)
            self.blocks.append(fault_set.label(block))
            groups.setdefault(fault_set.group(block), []).append((q, restored))
        for group, rows in groups.items():
            part = self.faulted.values(group, [p for _, p in rows])
            for r, (q, _) in enumerate(rows):
                for c in range(self.faulted.K):
                    vals[c][q] = part[c][r]
        return vals

    def classify(self, points, progress=None, cancelled=None, chunk=5000):
        """Unit name for every point: the youngest unit k whose cumulative field F_k is positive,
        otherwise the oldest unit."""
        out = []
        n = len(points)
        last = len(self.order) - 1
        self.blocks = []
        for s in range(0, n, chunk):
            if cancelled and cancelled():
                raise Cancelled()
            part = points[s:s + chunk]
            if self.faulted:
                vals = self._faulted_values(part)
            else:
                vals = self.system.evaluate_many([self._norm(p) for p in part])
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


def clip_mesh(verts, tris, keep_flags):
    """Keeps the triangles whose flag is True and drops the unused vertices.

    keep_flags[i] belongs to tris[i] (the caller tests the triangle centroids against a closed mesh or a surface).
    Returns (verts, tris); both are empty when nothing is kept."""
    if len(keep_flags) != len(tris):
        raise ValueError("clip_mesh: one flag per triangle is required.")
    remap, new_verts, new_tris = {}, [], []
    for flag, tri in zip(keep_flags, tris, strict=False):
        if not flag:
            continue
        row = []
        for v in tri:
            if v not in remap:
                remap[v] = len(new_verts)
                new_verts.append(verts[v])
            row.append(remap[v])
        new_tris.append(tuple(row))
    return new_verts, new_tris


# ================================================================ mesh repair: hole filling, orientation
EAR_CLIP_LIMIT = 300            # holes up to this many edges are triangulated by ear clipping (better triangles)
MAX_HOLE_EDGES = 5000           # larger holes are left alone; up to this size a fan around the centre is used


def boundary_loops(tris):
    """Closed loops of open (boundary) edges: ([loop of vertex indices following the triangle directions], skipped).

    skipped counts the loops that touch each other or a vertex used by several open edges (they are not filled)."""
    count, direction = {}, {}
    for a, b, c in tris:
        if a < 0:
            continue
        for u, v in ((a, b), (b, c), (c, a)):
            key = (u, v) if u < v else (v, u)
            count[key] = count.get(key, 0) + 1
            direction[key] = (u, v)
    nxt = {}
    for key, n in count.items():
        if n == 1:
            u, v = direction[key]
            nxt.setdefault(u, []).append(v)
    used, loops, skipped = set(), [], 0
    for a in list(nxt):
        for b in nxt[a]:
            if (a, b) in used:
                continue
            loop, cur, to, ok = [a], a, b, True
            while True:
                used.add((cur, to))
                if to == a:
                    break
                loop.append(to)
                outs = [w for w in nxt.get(to, ()) if (to, w) not in used]
                if not outs or len(loop) > MAX_HOLE_EDGES + 1:
                    ok = False
                    break
                cur, to = to, outs[0]
            if ok and all(len(nxt[x]) == 1 for x in loop):
                loops.append(loop)
            else:
                skipped += 1
    return loops, skipped


def _newell(pts):
    nx = ny = nz = 0.0
    for i, (x0, y0, z0) in enumerate(pts):
        x1, y1, z1 = pts[(i + 1) % len(pts)]
        nx += (y0 - y1) * (z0 + z1)
        ny += (z0 - z1) * (x0 + x1)
        nz += (x0 - x1) * (y0 + y1)
    return nx, ny, nz


def triangulate_polygon(pts):
    """Triangulates a (nearly planar) polygon by ear clipping in its best-fit plane.

    pts: [(x, y, z)] in order; returns [(i, j, k)] indices into pts with the winding of the polygon, or None when the
    polygon is degenerate. Self-overlapping outlines still terminate (the flattest corner is cut off)."""
    n = len(pts)
    if n < 3:
        return None
    nx, ny, nz = _newell(pts)
    ln = math.sqrt(nx * nx + ny * ny + nz * nz)
    if ln < 1e-18:
        return None
    nx, ny, nz = nx / ln, ny / ln, nz / ln
    ref = (1.0, 0.0, 0.0) if abs(nx) < 0.9 else (0.0, 1.0, 0.0)
    ux, uy, uz = ny * ref[2] - nz * ref[1], nz * ref[0] - nx * ref[2], nx * ref[1] - ny * ref[0]
    ul = math.sqrt(ux * ux + uy * uy + uz * uz)
    ux, uy, uz = ux / ul, uy / ul, uz / ul
    vx, vy, vz = ny * uz - nz * uy, nz * ux - nx * uz, nx * uy - ny * ux
    ox, oy, oz = pts[0]
    p2 = [((x - ox) * ux + (y - oy) * uy + (z - oz) * uz, (x - ox) * vx + (y - oy) * vy + (z - oz) * vz)
          for x, y, z in pts]
    if n == 3:
        return [(0, 1, 2)]

    def cross(i, j, k):
        return (p2[j][0] - p2[i][0]) * (p2[k][1] - p2[i][1]) - (p2[j][1] - p2[i][1]) * (p2[k][0] - p2[i][0])

    def inside(i, j, k, q):
        """q lies in the triangle ijk or on its border (a polygon vertex touching the border blocks the ear)."""
        if q in (i, j, k) or any(p2[q] == p2[c] for c in (i, j, k)):
            return False
        d1, d2, d3 = cross(i, j, q), cross(j, k, q), cross(k, i, q)
        return d1 >= -1e-12 and d2 >= -1e-12 and d3 >= -1e-12

    idx = list(range(n))
    out = []
    while len(idx) > 3:
        m = len(idx)
        best, best_val = None, None
        for k in range(m):
            i0, i1, i2 = idx[k - 1], idx[k], idx[(k + 1) % m]
            c = cross(i0, i1, i2)
            if best_val is None or c > best_val:
                best, best_val = k, c                 # fallback: the most convex corner
            if c <= 1e-12:
                continue
            if any(inside(i0, i1, i2, j) for j in idx if j not in (i0, i1, i2)):
                continue
            best = k
            break
        i0, i1, i2 = idx[best - 1], idx[best], idx[(best + 1) % len(idx)]
        out.append((i0, i1, i2))
        idx.pop(best)
    out.append((idx[0], idx[1], idx[2]))
    return out


def fill_holes(verts, tris, max_edges=MAX_HOLE_EDGES):
    """Closes the open boundary loops of a consistently oriented mesh.

    Small holes get an ear-clipped triangulation of their outline, larger ones a fan around the loop centre (a new
    vertex). The new triangles continue the orientation of their neighbours. Returns
    (verts, tris, filled, skipped, added triangles)."""
    verts = list(verts)
    tris = list(tris)
    loops, skipped = boundary_loops(tris)
    filled = added = 0
    for loop in loops:
        if len(loop) > max_edges:
            skipped += 1
            continue
        ring = list(reversed(loop))                        # the new triangles must run against the open edges
        pts = [verts[i] for i in ring]
        if len(ring) <= EAR_CLIP_LIMIT:
            pieces = triangulate_polygon(pts)
            new = [(ring[a], ring[b], ring[c]) for a, b, c in pieces] if pieces else None
        else:
            cx = sum(p[0] for p in pts) / len(pts)
            cy = sum(p[1] for p in pts) / len(pts)
            cz = sum(p[2] for p in pts) / len(pts)
            verts.append((cx, cy, cz))
            centre = len(verts) - 1
            new = [(ring[i], ring[(i + 1) % len(ring)], centre) for i in range(len(ring))]
        if not new:
            skipped += 1
            continue
        tris.extend(new)
        filled += 1
        added += len(new)
    return verts, tris, filled, skipped, added


def repair_mesh(verts, tris, fill=True, orient=True, drop_degenerate=True, max_hole_edges=MAX_HOLE_EDGES, tol=None):
    """Repairs a triangle mesh: welds coincident vertices, removes degenerate and duplicate triangles, makes the
    orientation consistent, closes holes and turns closed pieces that are inside out.

    Returns (verts, tris, info); info has the counts of what was done plus 'before' / 'after' MeshReports.
    Non-manifold edges and pinched holes cannot be repaired here - they stay and are reported."""
    before = meshquery.analyze_mesh(verts, tris, tol)
    v, t, _merged = meshquery.weld_vertices(verts, tris, tol)
    info = {"before": before, "welded": before.merged, "degenerate_removed": 0, "duplicates_removed": 0, "flipped": 0,
            "holes_filled": 0, "holes_skipped": 0, "triangles_added": 0, "pieces_turned": 0}
    if drop_degenerate:
        size = max(meshquery._bbox_size(v), 1e-12)
        keep, seen = [], set()
        for tri in t:
            a, b, c = tri
            if a < 0 or a == b or b == c or a == c or meshquery.triangle_area2(v, tri) <= 2e-12 * size * size:
                info["degenerate_removed"] += 1
                continue
            key = tuple(sorted(tri))
            if key in seen:
                info["duplicates_removed"] += 1
                continue
            seen.add(key)
            keep.append(tri)
        t = keep
    else:
        t = [x for x in t if x[0] >= 0]
    if orient:
        t, info["flipped"] = meshquery.orient_consistently(t)
    if fill and t:
        v, t, info["holes_filled"], info["holes_skipped"], info["triangles_added"] = fill_holes(v, t, max_hole_edges)
    if orient and t:
        t, info["pieces_turned"] = meshquery.turn_inside_out_pieces(v, t)
    info["after"] = meshquery.analyze_mesh(v, t, tol)
    return v, t, info


def prepare_for_inside(verts, tris, auto_repair=True):
    """Checks a mesh before a point-in-mesh calculation (assign_inside, clipping by volume) and repairs a copy.

    Returns (verts, tris, report, info): the mesh to use (the repaired copy when auto_repair was needed and done,
    otherwise the given one), the MeshReport of the given mesh and the repair_mesh info (None when nothing was
    repaired). The mesh that was passed in is never modified."""
    report = meshquery.analyze_mesh(verts, tris)
    if report.suitable_for_inside or not auto_repair or not tris:
        return verts, tris, report, None
    v, t, info = repair_mesh(verts, tris)
    return v, t, report, info
