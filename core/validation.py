"""Cross-validation and model check against the drillholes. Pure Python.

Schemes: 'fit' (nothing left out: how well the model reproduces its own data), 'hole' (leave one drillhole out),
'kfold' (the drillholes in k groups) and, for grades, 'sample' (leave one sample out).

Geology: the model is rebuilt without the held-out holes and their logged intervals are compared with the units that it
predicts along them. Grades: the values at the held-out samples are estimated with the same method and settings as the
blocks (IDW, nearest neighbour, kriging). The folds are reproducible (ordered by a hash of the hole id)."""
import copy
import hashlib
import math

from .util import Cancelled

FIT, HOLE, KFOLD, SAMPLE = "fit", "hole", "kfold", "sample"
MAX_PARTS = 400             # samples along one logged interval
MAX_SAMPLE_FOLDS = 20000


def folds(keys, scheme, k=5):
    """[set of keys to leave out]; for 'fit' one empty set (test everything, leave nothing out)."""
    unique = list(dict.fromkeys(keys))
    if scheme == FIT:
        return [set()]
    if scheme in (HOLE, SAMPLE):
        if len(unique) < 2:
            raise ValueError("Cross-validation needs at least two drillholes.")
        return [{key} for key in unique]
    if scheme != KFOLD:
        raise ValueError("Unknown validation scheme: %r" % (scheme,))
    if not 2 <= k <= len(unique):
        raise ValueError("The number of folds must be between 2 and the number of drillholes (%d)." % len(unique))
    ordered = sorted(unique, key=lambda key: hashlib.sha256(str(key).encode("utf-8")).hexdigest())
    return [set(ordered[i::k]) for i in range(k)]


# ================================================================ geology
def without_holes(drill, holes):
    """A view of the drillhole data whose geology lacks the holes (collars and trajectories are shared)."""
    view = copy.copy(drill)
    view.geology = [row for row in drill.geology if row[0] not in holes]
    return view


def _intervals(drill, order):
    """{hole: [(from, to, unit)]} of the logged intervals that belong to units of the chronology."""
    out = {}
    for hole, (_starts, rows) in sorted(drill.lithology_lookup().items()):
        if hole in drill.trajectories:
            kept = [(f, t, u) for f, t, u in rows if u in order]
            if kept:
                out[hole] = kept
    return out


def geology_validation(drill, order, fit, scheme=HOLE, k=5, step=1.0, progress=None, cancelled=None):
    """-> report dict. fit(training drill data, held-out holes) -> classify(points) -> [unit].

    Report: intervals [(hole, from, to, logged, predicted, share correct, depths tested)], units {unit: (logged m,
    predicted m, correct m)}, confusion {(logged, predicted): m}, holes {hole: (m, correct m)}, contacts [(hole,
    logged depth, upper, lower, depth error or None)], accuracy, failed [holes of folds that could not be fitted]."""
    order = set(order)
    logged = _intervals(drill, order)
    if not logged:
        raise ValueError("The drillholes have no interval of a unit of the chronology.")
    plan = folds(sorted(logged), scheme, k)
    report = {"scheme": scheme, "folds": len(plan), "intervals": [], "units": {}, "confusion": {}, "holes": {},
              "contacts": [], "failed": [], "mismatch": []}
    for number, out in enumerate(plan):
        if cancelled and cancelled():
            raise Cancelled()
        tested = sorted(out) if out else sorted(logged)
        try:
            classify = fit(without_holes(drill, out) if out else drill, out)
        except Cancelled:
            raise
        except ValueError:                      # e.g. too little data left to fit a model
            report["failed"].extend(tested)
            continue
        for hole in tested:
            _test_hole(report, hole, logged[hole], drill.trajectories[hole], classify, step)
        if progress:
            progress((number + 1) / len(plan))
    total = sum(m for m, _c in report["holes"].values())
    report["length"] = total
    report["accuracy"] = sum(c for _m, c in report["holes"].values()) / total if total > 0 else None
    return report


def _test_hole(report, hole, intervals, trajectory, classify, step):
    depths, sizes, truth, owner = [], [], [], []
    for number, (f, t, unit) in enumerate(intervals):
        parts = min(MAX_PARTS, max(1, int(math.ceil((t - f) / step))))
        for j in range(parts):
            depths.append(f + (j + 0.5) * (t - f) / parts)
            sizes.append((t - f) / parts)
            truth.append(unit)
            owner.append(number)
    predicted = classify([trajectory.position_at(d) for d in depths])
    good = [p == u for p, u in zip(predicted, truth, strict=True)]
    for unit, guess, size, ok in zip(truth, predicted, sizes, good, strict=True):
        report["units"].setdefault(unit, [0.0, 0.0, 0.0])[0] += size
        report["units"].setdefault(guess, [0.0, 0.0, 0.0])[1] += size
        if ok:
            report["units"][unit][2] += size
        report["confusion"][(unit, guess)] = report["confusion"].get((unit, guess), 0.0) + size
    report["holes"][hole] = (sum(sizes), sum(s for s, ok in zip(sizes, good, strict=True) if ok))
    for number, (f, t, unit) in enumerate(intervals):
        mine = [q for q, o in enumerate(owner) if o == number]
        lengths = {}
        for q in mine:
            lengths[predicted[q]] = lengths.get(predicted[q], 0.0) + sizes[q]
        share = sum(sizes[q] for q in mine if good[q]) / (t - f)
        report["intervals"].append((hole, f, t, unit, max(lengths, key=lengths.get), share, len(mine)))
    for q in range(len(depths)):
        if not good[q]:
            report["mismatch"].append((hole, depths[q] - sizes[q] / 2.0, depths[q] + sizes[q] / 2.0))
    _contacts(report, hole, intervals, depths, predicted)


def _contacts(report, hole, intervals, depths, predicted):
    """For every logged contact the distance to the nearest predicted contact of the same two units."""
    changes = {}
    for q in range(len(depths) - 1):
        if predicted[q] != predicted[q + 1]:
            changes.setdefault((predicted[q], predicted[q + 1]), []).append((depths[q] + depths[q + 1]) / 2.0)
    for (_f, t, upper), (f2, _t2, lower) in zip(intervals, intervals[1:], strict=False):
        if upper != lower and abs(f2 - t) <= 0.5:               # a contact, not a gap in the log
            found = changes.get((upper, lower), ())
            error = min((d - t for d in found), key=abs, default=None)
            report["contacts"].append((hole, t, upper, lower, error))


# ================================================================ grades
class _Targets:
    """Sample positions dressed as the blocks of a model, so that the block estimators run on them unchanged."""

    class _Grid:
        def __init__(self, points):
            self.points = points
            self.total_blocks = len(points)

        @staticmethod
        def ijk(i):
            return i, 0, 0

        def center(self, i, _j, _k):
            return self.points[i]

    def __init__(self, samples):
        self.grid = self._Grid([(s[0], s[1], s[2]) for s in samples])
        self.attributes = {"active": [True] * len(samples), "lithology": [s[4] for s in samples]}


def grade_validation(samples, holes, estimate, scheme=HOLE, k=5, progress=None, cancelled=None):
    """-> [(hole, x, y, z, unit, actual, predicted or None, kriging variance or None)].

    samples: [(x, y, z, value, unit)], holes: the hole id of every sample; estimate(targets, training samples, field)
    writes targets.attributes[field] (and field + '_kv' for kriging), like the functions of core/estimation.py."""
    if len(samples) != len(holes):
        raise ValueError("Every sample needs a hole id.")
    if scheme == SAMPLE:
        if len(samples) > MAX_SAMPLE_FOLDS:
            raise ValueError("Leave-one-sample-out is limited to %d samples - use drillholes." % MAX_SAMPLE_FOLDS)
        keys = list(range(len(samples)))
    else:
        keys = list(holes)
    plan = folds(keys, scheme, k)
    groups = {}
    for i, key in enumerate(keys):
        groups.setdefault(key, []).append(i)
    rows = [None] * len(samples)
    for number, out in enumerate(plan):
        if cancelled and cancelled():
            raise Cancelled()
        test = sorted(i for key in out for i in groups[key]) if out else list(range(len(samples)))
        held = set(test) if out else set()
        train = [s for i, s in enumerate(samples) if i not in held]
        targets = _Targets([samples[i] for i in test])
        estimate(targets, train, "cv")
        values = targets.attributes["cv"]
        variances = targets.attributes.get("cv_kv") or [None] * len(test)
        for i, value, variance in zip(test, values, variances, strict=True):
            x, y, z, actual, unit = samples[i]
            rows[i] = (holes[i], x, y, z, unit, actual, value, variance)
        if progress:
            progress((number + 1) / len(plan))
    return rows


def grade_statistics(rows):
    """Statistics of the (actual, predicted) pairs; None where they are not defined.

    n, missing (not estimated), mean_actual, mean_predicted, bias (mean of predicted - actual), mae, rmse, r
    (correlation), slope (of actual on predicted: 1 = no conditional bias), std_mean and std_var (kriging errors divided
    by the kriging standard deviation: ideally 0 and 1)."""
    pairs = [(r[5], r[6]) for r in rows if r[6] is not None]
    out = {"n": len(pairs), "missing": len(rows) - len(pairs), "mean_actual": None, "mean_predicted": None,
           "bias": None, "mae": None, "rmse": None, "r": None, "slope": None, "std_mean": None, "std_var": None}
    if not pairs:
        return out
    n = len(pairs)
    ma = math.fsum(a for a, _ in pairs) / n
    mp = math.fsum(p for _, p in pairs) / n
    out.update(mean_actual=ma, mean_predicted=mp, bias=mp - ma,
               mae=math.fsum(abs(p - a) for a, p in pairs) / n,
               rmse=math.sqrt(math.fsum((p - a) ** 2 for a, p in pairs) / n))
    va = math.fsum((a - ma) ** 2 for a, _ in pairs)
    vp = math.fsum((p - mp) ** 2 for _, p in pairs)
    cov = math.fsum((a - ma) * (p - mp) for a, p in pairs)
    if va > 0 and vp > 0:
        out["r"] = cov / math.sqrt(va * vp)
        out["slope"] = cov / vp
    scaled = [(r[6] - r[5]) / math.sqrt(r[7]) for r in rows if r[6] is not None and r[7] is not None and r[7] > 1e-12]
    if len(scaled) > 1:
        mean = math.fsum(scaled) / len(scaled)
        out["std_mean"] = mean
        out["std_var"] = math.fsum((v - mean) ** 2 for v in scaled) / (len(scaled) - 1)
    return out
