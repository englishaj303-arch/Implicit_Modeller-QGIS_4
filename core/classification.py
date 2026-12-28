"""Resource classification (Measured / Indicated / Inferred) of estimated blocks.

A block gets the highest class whose enabled criteria it meets:
  * data support - at least `holes` drillholes and `samples` samples within `distance` of the block centre,
  * kriging variance - relative to the total sill of the variogram, at most `kv`.
Distances are measured in the search space of the estimate (the anisotropic ellipsoid, if one was used), and with
"restrict by domain" only samples of the block's domain count. Blocks without an estimated grade stay unclassified.

The thresholds are inputs of the person responsible for the estimate: the class is a geometric aid, not a
statement of compliance with JORC, NI 43-101 or another code.
"""
import math
from dataclasses import dataclass, field

from . import accel
from .util import Cancelled

MEASURED, INDICATED, INFERRED, UNCLASSIFIED = "Measured", "Indicated", "Inferred", "Unclassified"
CLASSES = (MEASURED, INDICATED, INFERRED)
CLASS_COLORS = {MEASURED: (200, 60, 60), INDICATED: (230, 180, 50), INFERRED: (70, 130, 200),
                UNCLASSIFIED: (170, 170, 170)}
SUFFIX = "_class"
_CHUNK = 2_000_000          # blocks x samples of one NumPy distance matrix


@dataclass(frozen=True)
class ClassLimits:
    distance: float
    holes: int
    samples: int
    kv: float               # kriging variance / total sill


@dataclass(frozen=True)
class Criteria:
    measured: ClassLimits = ClassLimits(25.0, 3, 8, 0.35)
    indicated: ClassLimits = ClassLimits(50.0, 2, 4, 0.6)
    inferred: ClassLimits = ClassLimits(100.0, 1, 1, 1.2)
    use_support: bool = True
    use_kv: bool = False

    def limits(self):
        return (self.measured, self.indicated, self.inferred)

    def validate(self):
        if not (self.use_support or self.use_kv):
            raise ValueError("Choose at least one classification criterion.")
        m, i, f = self.limits()
        for lim in (m, i, f):
            if self.use_support and not (math.isfinite(lim.distance) and lim.distance > 0 and lim.holes >= 1
                                         and lim.samples >= 1):
                raise ValueError("Classification: distance must be positive, holes and samples at least 1.")
            if self.use_kv and not (math.isfinite(lim.kv) and lim.kv > 0):
                raise ValueError("Classification: the kriging variance limit must be positive.")
        for better, worse in ((m, i), (i, f)):
            if self.use_support and (better.distance > worse.distance or better.holes < worse.holes
                                     or better.samples < worse.samples):
                raise ValueError("Classification limits must not be looser for a higher class (distance, holes, "
                                 "samples).")
            if self.use_kv and better.kv > worse.kv:
                raise ValueError("Classification limits must not be looser for a higher class (kriging variance).")


@dataclass
class Support:
    """What an estimate was made from; stored in model.meta[grade attribute]."""

    samples: list                       # [(x, y, z, value, domain)] as given to the estimation
    holes: list = field(default_factory=list)          # hole id of every sample
    ellipsoid: object = None
    restrict_domain: bool = False
    sill: float = None                  # total sill of the variogram (ordinary kriging only)


def classify(model, grade_field, criteria=None, progress=None, cancelled=None):
    """Writes model.attributes[grade_field + '_class'] ('Measured', 'Indicated', 'Inferred' or '' = unclassified) and
    returns {class: number of active blocks}."""
    criteria = criteria or Criteria()
    criteria.validate()
    a = model.attributes
    grades = a.get(grade_field)
    support = model.meta.get(grade_field)
    if grades is None or support is None:
        raise ValueError("Classification needs a grade estimated in this block model - run Estimate Grade first.")
    kv = a.get(grade_field + "_kv")
    if criteria.use_kv and (kv is None or not support.sill):
        raise ValueError("The kriging variance criterion needs a grade estimated by Ordinary Kriging.")
    idxs = [i for i in range(model.grid.total_blocks) if a["active"][i] and grades[i] is not None]
    met = [[True, True, True] for _ in idxs]
    if criteria.use_support:
        met = _support_met(model, idxs, support, criteria.limits(), progress, cancelled)
    column = [""] * model.grid.total_blocks
    counts = dict.fromkeys(CLASSES + (UNCLASSIFIED,), 0)
    for flags, i in zip(met, idxs, strict=True):
        for name, lim, ok in zip(CLASSES, criteria.limits(), flags, strict=True):
            if ok and (not criteria.use_kv or (kv[i] is not None and kv[i] / support.sill <= lim.kv)):
                column[i] = name
                break
    for i in range(model.grid.total_blocks):
        if a["active"][i]:
            counts[column[i] or UNCLASSIFIED] += 1
    a[grade_field + SUFFIX] = column
    if progress:
        progress(1.0)
    return counts


def _support_met(model, idxs, support, limits, progress, cancelled):
    """[[measured ok, indicated ok, inferred ok]] of the blocks idxs (data support only)."""
    centres = [model.grid.center(*model.grid.ijk(i)) for i in idxs]
    points = [(s[0], s[1], s[2]) for s in support.samples]
    if support.ellipsoid is not None and not support.ellipsoid.is_isotropic:
        centres, points = support.ellipsoid.transform(centres), support.ellipsoid.transform(points)
    numbers = {}
    holes = [numbers.setdefault(h, len(numbers)) for h in support.holes]
    domains = [s[4] for s in support.samples]
    lith = model.attributes.get("lithology") if support.restrict_domain else None
    want = [lith[i] if lith is not None else "" for i in idxs]
    if len(holes) != len(points):
        raise ValueError("Every sample needs a hole id.")
    if not points:
        return [[False] * 3 for _ in idxs]
    radius = max(lim.distance for lim in limits)
    cells = {}                                                  # spatial hash, cell = the largest distance
    for k, p in enumerate(points):
        cells.setdefault(tuple(int(math.floor(v / radius)) for v in p), []).append(k)
    groups = {}
    for q, c in enumerate(centres):
        groups.setdefault(tuple(int(math.floor(v / radius)) for v in c), []).append(q)
    np = accel.np_or_none()
    if np is not None:
        try:
            return _met_numpy(np, centres, points, holes, domains, want, cells, groups, limits, progress, cancelled)
        except Cancelled:
            raise
        except Exception as exc:  # noqa: BLE001 - fallback: pure Python
            accel.note_fallback("classification", exc)
    out = [None] * len(centres)
    done = 0
    for key, members in groups.items():
        near = _near(cells, key)
        for q in members:
            if done % 200 == 0:
                if cancelled and cancelled():
                    raise Cancelled()
                if progress:
                    progress(done / len(centres))
            done += 1
            cx, cy, cz = centres[q]
            dist = [((points[k][0] - cx) ** 2 + (points[k][1] - cy) ** 2 + (points[k][2] - cz) ** 2, holes[k])
                    for k in near if not want[q] or domains[k] == want[q]]
            flags = []
            for lim in limits:
                inside = [h for d2, h in dist if d2 <= lim.distance * lim.distance]
                flags.append(len(inside) >= lim.samples and len(set(inside)) >= lim.holes)
            out[q] = flags
    return out


def _near(cells, key):
    """Sample numbers of the 27 cells around a cell, ordered by their number."""
    return sorted(k for a in (-1, 0, 1) for b in (-1, 0, 1) for c in (-1, 0, 1)
                  for k in cells.get((key[0] + a, key[1] + b, key[2] + c), ()))


def _met_numpy(np, centres, points, holes, domains, want, cells, groups, limits, progress, cancelled):
    C, P = np.asarray(centres, dtype=float), np.asarray(points, dtype=float)
    H = np.asarray(holes)
    codes = {}
    D = np.asarray([codes.setdefault(d, len(codes)) for d in domains])
    W = np.asarray([codes.get(d, -2) if d else -1 for d in want])           # -1 = no domain filter
    out = np.zeros((len(C), 3), dtype=bool)
    done = 0
    for key, members in groups.items():
        near = _near(cells, key)
        if not near:
            done += len(members)
            continue
        near = np.asarray(near)
        near = near[np.argsort(H[near], kind="stable")]                     # samples of one hole side by side
        starts = np.flatnonzero(np.r_[True, H[near][1:] != H[near][:-1]])
        step = max(1, _CHUNK // len(near))
        for s in range(0, len(members), step):
            if cancelled and cancelled():
                raise Cancelled()
            rows = np.asarray(members[s:s + step])
            d2 = ((C[rows, None, :] - P[None, near, :]) ** 2).sum(axis=2)
            allowed = (W[rows, None] == -1) | (W[rows, None] == D[None, near])
            for c, lim in enumerate(limits):
                inside = allowed & (d2 <= lim.distance * lim.distance)
                nholes = np.logical_or.reduceat(inside, starts, axis=1).sum(axis=1)
                out[rows, c] = (inside.sum(axis=1) >= lim.samples) & (nholes >= lim.holes)
            done += len(rows)
            if progress:
                progress(done / len(C))
    return out.tolist()
