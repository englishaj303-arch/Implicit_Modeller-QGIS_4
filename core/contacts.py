"""Contact types of the chronology: erosion surfaces, veins and intrusions. Pure Python.

Every unit of the chronology (youngest first) has one type:
  * conformable - the next unit below follows without a break,
  * erosional   - the BASE of the unit is an erosion surface: it cuts everything older,
  * vein        - a tabular body with a hanging wall and a footwall (core/veins.py), not a layer of the sequence,
  * intrusion   - an irregular cross-cutting body (indicator RBF), not a layer of the sequence.
Erosion surfaces split the layers into series. Each series is interpolated from its own data only, and cut by the
erosion surface below the series above it. Veins and intrusions cut the layers and the veins / intrusions listed below
them; an erosion surface listed above them truncates them. With only conformable contacts use core/modelling.py."""
import math
from itertools import product

from . import faults as faultlib
from . import interpretation, modelling
from .util import Cancelled
from .veins import MIN_INTERCEPTS, Vein, merged_intercept

CONFORMABLE, EROSIONAL, VEIN, INTRUSION = "conformable", "erosional", "vein", "intrusion"
TYPES = (CONFORMABLE, EROSIONAL, VEIN, INTRUSION)
CROSS_CUTTING = (VEIN, INTRUSION)
VEIN_CELLS = {"Coarse (fast)": 50, "Medium": 80, "Fine (slow)": 120}


def clean_types(data):
    """{unit: type} without unknown entries (conformable is the default and is not stored)."""
    if not isinstance(data, dict):
        return {}
    return {str(k): v for k, v in data.items() if v in TYPES and v != CONFORMABLE}


def is_plain(order, types):
    """True when every contact is conformable (the last layer has nothing below it to erode)."""
    used = [types.get(u, CONFORMABLE) for u in order]
    if any(t in CROSS_CUTTING for t in used):
        return False
    return not any(t == EROSIONAL for t in used[:-1])


def split(order, types):
    """(stack, series, cross): the layers, the index ranges [(first, last)] of the series in the stack and the
    cross-cutting units, all youngest first."""
    stack = [u for u in order if types.get(u, CONFORMABLE) not in CROSS_CUTTING]
    cross = [u for u in order if types.get(u, CONFORMABLE) in CROSS_CUTTING]
    series, first = [], 0
    for i, unit in enumerate(stack):
        if i == len(stack) - 1 or types.get(unit) == EROSIONAL:
            series.append((first, i))
            first = i + 1
    return stack, series, cross


def hole_logs(drill):
    """[(hole, [(from, to, unit)], position_at)] of the logged holes."""
    out = []
    for hole, (_starts, intervals) in sorted(drill.lithology_lookup().items()):
        trajectory = drill.trajectories.get(hole)
        if trajectory is not None:
            out.append((hole, intervals, trajectory.position_at))
    return out


class ContactModel:
    """The values of all units of the chronology at any point (positive inside the unit). It has the interface of
    modelling.FaultedInterpolant (faults, K, values), so that modelling.faulted_fields can use it."""

    def __init__(self, logs, order, types, bounds, resolution="Medium", smoothing=1e-3, ztop=None, progress=None,
                 cancelled=None, controls=None, rbf_mode="auto", structures=None, structure_weight=1.0, faults=None,
                 extension=0.0, warns=None):
        self.order = modelling._unique(order)
        self.types = {u: types.get(u, CONFORMABLE) for u in self.order}
        self.stack, self.series, self.cross = split(self.order, self.types)
        if not self.stack:
            raise ValueError("The chronology needs at least one layer that is not a vein or an intrusion.")
        self.K = len(self.order)
        self.warns = [] if warns is None else warns
        if not isinstance(resolution, tuple) and resolution not in modelling.RESOLUTIONS:
            resolution = "Medium"
        cells, max_n = modelling.limits(resolution)
        self.grid = modelling.Grid(bounds, cells, ztop)
        self.faults = faultlib.FaultSet(faults or [])
        self._cancelled = cancelled
        grid = self.grid
        self.cell = min(grid.sx, grid.sy, grid.sz)
        diag = math.sqrt((grid.nx * grid.sx) ** 2 + (grid.ny * grid.sy) ** 2 + (grid.nz * grid.sz) ** 2)
        step = max(0.5, diag / 150.0)
        samples = self._samples(logs, step)
        if not any(unit in set(self.stack) for _, unit in samples):
            raise ValueError("The drillhole samples contain fewer than two units from the chronology.")

        items = modelling.controls_with_step(controls, bounds)
        control_points = self._control_points(items)
        measured = list(structures or ())

        def fit(rows, k, label, extra, bedding, part):
            return modelling.FaultedInterpolant(
                self.faults, rows, k, label, grid.norm, diag, grid.scale, max_n, smoothing, part, cancelled, extra,
                rbf_mode, bedding, structure_weight, self.warns)

        # erosion surfaces: one indicator per series boundary, from all layers
        number = {u: i for i, u in enumerate(self.stack)}
        layers = [(p, number[u]) for p, u in samples if u in number]
        ends = [last for _, last in self.series[:-1]]
        total = len(ends) + len(self.series) + len(self.cross)
        self.erosion = None
        if ends:
            self.erosion = fit(layers, len(ends), lambda tag, k: 1.0 if tag <= ends[k] else -1.0,
                               [(p, [c[e] for e in ends]) for p, c in control_points], None,
                               modelling._sub(progress, 0.0, len(ends) / total))
        # the layers inside each series, from the data of that series
        nearest = self._series_of_measurements(layers, measured)
        self.inner = []
        for j, (first, last) in enumerate(self.series):
            rows = [(p, t) for p, t in layers if first <= t <= last]
            if last == first:
                self.inner.append(None)
                continue
            if not rows:
                self.warns.append("A series of the chronology has no data and is left empty.")
                self.inner.append(False)
                continue
            extra = [(p, c[first:last]) for p, c in control_points
                     if not any(c[e] == 0.0 for e in ends)
                     and (first == 0 or c[first - 1] != 1.0) and (last == len(self.stack) - 1 or c[last] != -1.0)]
            self.inner.append(fit(rows, last - first, lambda tag, k, first=first: 1.0 if tag <= first + k else -1.0,
                                  extra, [m for m, s in zip(measured, nearest, strict=True) if s == j],
                                  modelling._sub(progress, (len(ends) + j) / total, (len(ends) + j + 1) / total)))
        # intrusions (indicator) and veins (two surfaces)
        self.intrusions, self.veins = {}, {}
        for unit in self.cross:
            if cancelled and cancelled():
                raise Cancelled()
            if self.types[unit] == INTRUSION:
                rows = [(p, u == unit) for p, u in samples]
                if any(tag for _, tag in rows):
                    self.intrusions[unit] = fit(rows, 1, lambda tag, k: 1.0 if tag else -1.0, None, None, None)
                else:
                    self.warns.append("Unit %s has no data." % unit)
            else:
                self.veins[unit] = self._veins(logs, unit, step, extension, resolution)
        if progress:
            progress(1.0)

    # ------------------------------------------------------------ data
    @staticmethod
    def _samples(logs, step):
        out = []
        for _hole, intervals, position in logs:
            for f, t, unit in intervals:
                n = min(500, max(1, int(math.ceil((t - f) / step))))
                out.extend((position(f + (k + 0.5) * (t - f) / n), unit) for k in range(n))
        return out

    def _control_points(self, items):
        """[(point, cumulative labels of the layers)] of the interpretation (items with veins are left out)."""
        out = []
        for item in items or ():
            pts, _skipped = interpretation.control_points(
                [item], lambda kind, units: interpretation.stratigraphic_labels(self.stack, kind, units),
                item.get("_step", 1.0))
            out.extend(pts)
        return out

    def _series_of_measurements(self, layers, measured):
        """A bedding measurement belongs to the series of the nearest layer sample."""
        out = []
        for m in measured:
            unit = min((math.dist(p, m.point), t) for p, t in layers)[1]
            out.append(next(j for j, (first, last) in enumerate(self.series) if first <= unit <= last))
        return out

    def _veins(self, logs, unit, step, extension, resolution):
        """{data group: Vein} of one vein unit."""
        intercepts, barren, several = {}, {}, 0
        for hole, intervals, position in logs:
            own = [(f, t) for f, t, u in intervals if u == unit]
            if own:
                top, bottom, pieces = merged_intercept(own)
                several += pieces > 1
                block, first = self.faults.locate(position(top))
                _other, second = self.faults.locate(position(bottom))
                intercepts.setdefault(self.faults.group(block), []).append((first, second))
                continue
            path = {}
            for p, _u in self._samples([(hole, intervals, position)], step):
                block, restored = self.faults.locate(p)
                path.setdefault(self.faults.group(block), []).append(restored)
            for group, points in path.items():
                barren.setdefault(group, []).append(points)
        if several:
            self.warns.append("Vein %s: %d holes cut it more than once - the thickest intercept is used."
                              % (unit, several))
        cells = VEIN_CELLS.get(resolution, 80) if isinstance(resolution, str) else 60
        out = {}
        for group, rows in intercepts.items():
            if len(rows) < MIN_INTERCEPTS:
                self.warns.append("Vein %s: intercepts in fewer than %d holes - it is not modelled%s."
                                  % (unit, MIN_INTERCEPTS, " in one tectonic block" if len(self.faults) else ""))
                continue
            try:
                out[group] = Vein(rows, barren.get(group, ()), extension, cells, self._cancelled)
            except ValueError as exc:
                self.warns.append("Vein %s: %s" % (unit, exc))
        if not intercepts:
            self.warns.append("Unit %s has no data." % unit)
        return out

    # ------------------------------------------------------------ values
    def values(self, group, points):
        """One list per unit of the chronology (in its order), at points restored by the faults."""
        n = len(points)
        erosion = self.erosion.values(group, points) if self.erosion else []
        cross = self._cross_values(group, points, erosion, len(self.cross))
        host = [-max(column) for column in zip(*cross.values(), strict=True)] if cross else [math.inf] * n
        out = {unit: cross[unit] for unit in self.cross}
        for j, (first, last) in enumerate(self.series):
            inner = self.inner[j]
            F = inner.values(group, points) if inner else []
            for position, t in enumerate(range(first, last + 1)):
                column = []
                for q in range(n):
                    parts = [host[q]]
                    if inner is False:
                        parts.append(-1.0)
                    elif inner is not None:
                        if position > 0:
                            parts.append(-F[position - 1][q])
                        if position < last - first:
                            parts.append(F[position][q])
                    if j < len(self.series) - 1:
                        parts.append(erosion[j][q])
                    parts.extend(-erosion[i][q] for i in range(j))
                    column.append(min(1.0, min(parts)))
                out[self.stack[t]] = column
        return [out[unit] for unit in self.order]

    def _truncating(self, unit):
        """Indices of the erosion surfaces that are younger than a cross-cutting unit."""
        position = self.order.index(unit)
        return [j for j, (_first, last) in enumerate(self.series[:-1])
                if self.order.index(self.stack[last]) < position]

    def _cross_values(self, group, points, erosion, count):
        """{unit: values} of the first `count` cross-cutting units, truncated by erosion and by younger ones."""
        out = {}
        younger = [-math.inf] * len(points)
        for unit in self.cross[:count]:
            if unit in self.intrusions:
                raw = self.intrusions[unit].values(group, points)[0]
            else:
                vein = self.veins.get(unit, {}).get(group)
                raw = [vein.value(p) / self.cell for p in points] if vein else [-1.0] * len(points)
            cut = self._truncating(unit)
            column = [min([v, -younger[q]] + [-erosion[j][q] for j in cut]) for q, v in enumerate(raw)]
            out[unit] = column
            younger = [max(a, b) for a, b in zip(younger, column, strict=True)]
        return out

    # ------------------------------------------------------------ bodies
    def vein_mesh(self, unit, topo_fn=None):
        """(vertices, triangles) of a vein: below the topography, inside the model, per tectonic block."""
        verts, tris = [], []
        grid = self.grid
        box = ((grid.x0, grid.x0 + (grid.nx - 1) * grid.sx), (grid.y0, grid.y0 + (grid.ny - 1) * grid.sy),
               (grid.z0, grid.z0 + (grid.nz - 1) * grid.sz))
        position = self.cross.index(unit)
        for block in product((1, -1), repeat=len(self.faults)):
            if self._cancelled and self._cancelled():
                raise Cancelled()
            group = self.faults.group(block)
            vein = self.veins.get(unit, {}).get(group)
            if vein is None:
                continue
            shift = tuple(sum(f.slip[i] for f, side in zip(self.faults.faults, block, strict=True) if side > 0)
                          for i in range(3))
            restored = vein.midpoints()
            erosion = self.erosion.values(group, restored) if self.erosion else []
            older = self._cross_values(group, restored, erosion, position)
            clip = []
            for q, r in enumerate(restored):
                p = (r[0] + shift[0], r[1] + shift[1], r[2] + shift[2])
                limit = [min(p[i] - box[i][0], box[i][1] - p[i]) for i in range(3)]
                if topo_fn is not None:
                    limit.append(topo_fn(p[0], p[1]) - p[2])
                limit.extend(-erosion[j][q] * self.cell for j in self._truncating(unit))
                limit.extend(-older[u][q] * self.cell for u in older)
                at = p
                for f, side in zip(self.faults.faults, block, strict=True):
                    limit.append(side * f.distance(at))
                    if side > 0:
                        at = (at[0] - f.slip[0], at[1] - f.slip[1], at[2] - f.slip[2])
                clip.append(min(limit))
            v, t = vein.mesh(clip, shift)
            tris.extend(tuple(i + len(verts) for i in tri) for tri in t)
            verts.extend(v)
        return verts, tris


def build_model(logs, order, types, bounds, topo_fn, ztop, resolution="Medium", smoothing=1e-3, progress=None,
                cancelled=None, mesh_smooth=0, controls=None, rbf_mode="auto", structures=None, structure_weight=1.0,
                faults=None, extension=0.0, only=None):
    """-> ([(unit, verts, tris)], warnings); the counterpart of modelling.build_stratigraphic_model. only: build just
    this unit."""
    model = ContactModel(logs, order, types, bounds, resolution, smoothing, ztop,
                         modelling._sub(progress, 0.0, 0.4), cancelled, controls, rbf_mode, structures,
                         structure_weight, faults, extension)
    wanted = [u for u in model.order if only is None or u == only]
    bodies = {}
    for unit in wanted:
        if model.types[unit] == VEIN:
            v, t = model.vein_mesh(unit, topo_fn)
            if t:
                bodies[unit] = (v, t)
    on_grid = [i for i, u in enumerate(model.order) if u in wanted and model.types[u] != VEIN]
    if on_grid:
        fields = modelling.faulted_fields(model, lambda values: [values[i] for i in on_grid], model.grid, topo_fn,
                                          modelling._sub(progress, 0.4, 0.9), cancelled)
        for i, g in zip(on_grid, fields, strict=True):
            if cancelled and cancelled():
                raise Cancelled()
            modelling.finalize(g, model.grid, topo_fn)
            v, t = modelling.extract(g, model.grid, mesh_smooth)
            if t:
                bodies[model.order[i]] = (v, t)
    warns = list(dict.fromkeys(model.warns))
    warns += ["Unit %s: the model is empty (not present in the data or too thin for the selected resolution)" % u
              for u in wanted if u not in bodies]
    if progress:
        progress(1.0)
    return [(u,) + bodies[u] for u in wanted if u in bodies], warns


class Classifier:
    """The unit of arbitrary points (block model); the counterpart of modelling.StratigraphicClassifier."""

    def __init__(self, logs, order, types, bounds, resolution="Medium", smoothing=1e-3, progress=None,
                 cancelled=None, controls=None, rbf_mode="auto", structures=None, structure_weight=1.0, faults=None,
                 extension=0.0):
        self.model = ContactModel(logs, order, types, bounds, resolution, smoothing, None, progress, cancelled,
                                  controls, rbf_mode, structures, structure_weight, faults, extension)
        self.warns, self.blocks = self.model.warns, []

    def classify(self, points, progress=None, cancelled=None, chunk=2000):
        model, fault_set = self.model, self.model.faults
        out = [""] * len(points)
        self.blocks = [""] * len(points)
        for start in range(0, len(points), chunk):
            if cancelled and cancelled():
                raise Cancelled()
            groups = {}
            for q in range(start, min(len(points), start + chunk)):
                block, restored = fault_set.locate(points[q])
                self.blocks[q] = fault_set.label(block)
                groups.setdefault(fault_set.group(block), []).append((q, restored))
            for group, rows in groups.items():
                values = model.values(group, [p for _, p in rows])
                for (q, _p), column in zip(rows, zip(*values, strict=True), strict=True):
                    out[q] = model.order[column.index(max(column))]
            if progress:
                progress(min(1.0, (start + chunk) / max(1, len(points))))
        return out
