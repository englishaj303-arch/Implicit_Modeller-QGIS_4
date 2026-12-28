"""Radial basis functions (linear kernel phi(r)=r + linear polynomial).

Two implementations of the same mathematics:
  * NumPy (if available and enabled): np.linalg.solve + vectorised evaluation,
  * pure Python: Gaussian elimination with pivoting (fallback, no dependencies).
One factorisation serves several right-hand sides (several implicit fields).

Hermite (gradient) conditions: with `gradients` = [(point, direction)] the derivative of every field along the
direction is zero at the point (two directions in a bedding plane make the level surface follow the measured dip,
whatever the unknown size of the gradient is). phi(r)=r has no derivative at r=0, so such a system uses the cubic
kernel phi(r)=r^3 (with the same linear polynomial):

    f(x) = sum w_i |x - p_i|^3 - 3 sum c_j |x - q_j| (x - q_j).t_j + a0 + a.x

For large data sets the dense system (n x n) is too expensive. PartitionRBF splits the data into overlapping boxes
(patches) of a few hundred points, solves a small RBF in each and blends the local fits with compactly supported
Wendland weights that sum to one (partition of unity method). The cost grows linearly with the number of points
and no aggressive thinning of the data is needed. `make_rbf` chooses between the two.
"""
import math
from math import dist
from operator import mul

from . import accel
from .util import Cancelled


HERMITE_VALUE = 10.0        # smoothing of the values with the cubic kernel, relative to the model smoothing
HERMITE_GRADIENT = 0.1      # smoothing of the derivative conditions (divided by their weight)


def _cubic_dd(a, b, s, t):
    """Matrix entry of two derivative conditions (direction s at a, t at b): -s' H t, H the Hessian of |a - b|^3."""
    d = (a[0] - b[0], a[1] - b[1], a[2] - b[2])
    r = math.sqrt(d[0] * d[0] + d[1] * d[1] + d[2] * d[2])
    if r == 0.0:
        return 0.0
    return -3.0 * (r * sum(map(mul, s, t)) + sum(map(mul, d, s)) * sum(map(mul, d, t)) / r)


def _cubic_vd(p, q, t):
    """Matrix entry of a value condition at p and a derivative condition (direction t at q)."""
    d = (p[0] - q[0], p[1] - q[1], p[2] - q[2])
    return -3.0 * math.sqrt(d[0] * d[0] + d[1] * d[1] + d[2] * d[2]) * sum(map(mul, d, t))


class RBFSystem:
    def __init__(self, points, rhs_columns, smoothing=1e-3, progress=None, cancelled=None, gradients=None,
                 gradient_weight=1.0):
        """points: [(x,y,z)] (normalised recommended), rhs_columns: K lists of values.

        gradients: None = linear kernel, values only. A list [(point, direction)] (even an empty one) selects the cubic
        kernel; every field then has a zero derivative along each direction."""
        if len(points) < 4:
            raise ValueError("At least 4 control points are needed for an implicit model.")
        if not gradient_weight > 0:
            raise ValueError("The weight of the structural data must be positive.")
        self.points = points
        self.n = len(points)
        self.k = len(rhs_columns)
        self.cubic = gradients is not None
        self.gradients = list(gradients or ())
        self.g = len(self.gradients)
        self.value_smoothing = smoothing * (HERMITE_VALUE if self.cubic else 1.0)
        self.gradient_smoothing = smoothing * HERMITE_GRADIENT / gradient_weight
        self._np = None
        np = accel.np_or_none()
        if np is not None:
            try:
                self._solve_numpy(np, rhs_columns)
                if progress:
                    progress(1.0)
                return
            except Cancelled:
                raise
            except Exception as exc:  # noqa: BLE001 - fallback: pure Python
                accel.note_fallback("RBF", exc)
                self._np = None
        self._solve_python(rhs_columns, progress, cancelled)

    # ------------------------------------------------------------ NumPy
    def _solve_numpy(self, np, rhs_columns):
        n, g, k = self.n, self.g, self.k
        size = n + g                                        # unknown weights, then the linear polynomial
        P = np.asarray(self.points, dtype=float)
        Q = np.asarray([q for q, _ in self.gradients], dtype=float).reshape(g, 3)
        T = np.asarray([t for _, t in self.gradients], dtype=float).reshape(g, 3)
        A = np.zeros((size + 4, size + 4))
        for i in range(n):                                  # row by row: low memory
            r = np.sqrt(((P - P[i]) ** 2).sum(axis=1))
            A[i, :n] = r ** 3 if self.cubic else r
        A[np.arange(n), np.arange(n)] += self.value_smoothing
        for j in range(g):
            d = P - Q[j]
            A[:n, n + j] = -3.0 * np.sqrt((d ** 2).sum(axis=1)) * (d @ T[j])
            d = Q - Q[j]
            r = np.sqrt((d ** 2).sum(axis=1))
            safe = np.where(r > 0, r, 1.0)
            A[n:size, n + j] = -3.0 * (r * (T @ T[j]) + (d * T).sum(axis=1) * (d @ T[j]) / safe)
        A[n:size, :n] = A[:n, n:size].T
        A[np.arange(n, size), np.arange(n, size)] += self.gradient_smoothing
        A[:n, size] = 1.0
        A[:n, size + 1:] = P
        A[n:size, size + 1:] = T
        A[size:, :size] = A[:size, size:].T
        B = np.zeros((size + 4, k))
        B[:n, :] = np.asarray(rhs_columns, dtype=float).T
        try:
            sol = np.linalg.solve(A, B)
        except np.linalg.LinAlgError:                       # (nearly) singular: degenerate points, take the least squares one
            sol = np.linalg.lstsq(A, B, rcond=None)[0]
        if not np.all(np.isfinite(sol)):
            raise ValueError("non-finite solution")
        self._np = np
        self._P, self._Q, self._T = P, Q, T
        self._W = sol[:n, :]
        self._C = sol[n:size, :]
        self._poly = sol[size:, :]
        self.c = [self._C[:, c].tolist() for c in range(k)]
        self.w = [self._W[:, c].tolist() for c in range(k)]
        self.poly = [self._poly[:, c].tolist() for c in range(k)]

    # ------------------------------------------------------------ pure Python
    def _solve_python(self, rhs_columns, progress, cancelled):
        points, grads, n, g, k = self.points, self.gradients, self.n, self.g, self.k
        size = n + g
        m = size + 4
        A = []
        for i in range(n):
            pi = points[i]
            row = [dist(pi, pj) for pj in points]
            if self.cubic:
                row = [r * r * r for r in row]
            row[i] += self.value_smoothing
            row += [_cubic_vd(pi, q, t) for q, t in grads]
            row += [1.0, pi[0], pi[1], pi[2]]
            row += [rhs_columns[c][i] for c in range(k)]
            A.append(row)
        for j, (q, t) in enumerate(grads):
            row = [_cubic_vd(p, q, t) for p in points]
            row += [_cubic_dd(q, b, t, u) for b, u in grads]
            row[n + j] += self.gradient_smoothing
            row += [0.0, t[0], t[1], t[2]]
            row += [0.0] * k
            A.append(row)
        for q in range(4):
            row = [0.0] * (m + k)
            for i in range(n):
                row[i] = 1.0 if q == 0 else points[i][q - 1]
            for j, (_, t) in enumerate(grads):
                row[n + j] = 0.0 if q == 0 else t[q - 1]
            A.append(row)
        for c in range(m):
            if cancelled and cancelled():
                raise Cancelled()
            piv, best = c, abs(A[c][c])
            for r in range(c + 1, m):             # partial pivoting (no lambda in the loop)
                v = abs(A[r][c])
                if v > best:
                    piv, best = r, v
            if abs(A[piv][c]) < 1e-14:
                raise ValueError("Singular RBF system - the points are degenerate "
                                 "(e.g. they lie in one plane / line).")
            if piv != c:
                A[c], A[piv] = A[piv], A[c]
            rc = A[c]
            pc = rc[c]
            tail = rc[c:]
            for r in range(c + 1, m):
                rr = A[r]
                f = rr[c] / pc
                if f != 0.0:
                    rr[c:] = [a - f * b for a, b in zip(rr[c:], tail, strict=False)]
            if progress and c % 8 == 0:
                progress(c / m)
        sol = [[0.0] * m for _ in range(k)]
        for col in range(k):
            for r in range(m - 1, -1, -1):
                row = A[r]
                s = row[m + col] - sum(map(mul, row[r + 1:m], sol[col][r + 1:m]))
                sol[col][r] = s / row[r]
        self.w = [s[:n] for s in sol]
        self.c = [s[n:size] for s in sol]
        self.poly = [s[size:] for s in sol]

    # ------------------------------------------------------------ evaluation
    def evaluate_array(self, X):
        """NumPy array (m, K) of the values at the array of nodes X (m, 3), or None when NumPy is not used."""
        np = self._np
        if np is None:
            return None
        chunk = max(1, 3_000_000 // ((self.n + self.g) * 3))
        out = np.empty((len(X), self.k))
        for s in range(0, len(X), chunk):
            Xc = X[s:s + chunk]
            D = np.sqrt(((Xc[:, None, :] - self._P[None, :, :]) ** 2).sum(axis=2))
            if self.cubic:
                D = D ** 3
            out[s:s + chunk] = D @ self._W + self._poly[0] + Xc @ self._poly[1:4]
            if self.g:
                d = Xc[:, None, :] - self._Q[None, :, :]
                out[s:s + chunk] += (-3.0 * np.sqrt((d ** 2).sum(axis=2)) * (d * self._T[None]).sum(axis=2)) @ self._C
        return out

    def evaluate(self, x, y, z):
        """Values of all K fields at one point."""
        return [col[0] for col in self.evaluate_many([(x, y, z)])]

    def evaluate_many(self, nodes):
        """nodes: [(x,y,z)] -> K lists of values (one per field)."""
        if not nodes:
            return [[] for _ in range(self.k)]
        np = self._np
        if np is not None:
            try:
                out = self.evaluate_array(np.asarray(nodes, dtype=float))
                return [out[:, c].tolist() for c in range(self.k)]
            except Exception as exc:  # noqa: BLE001
                accel.note_fallback("RBF evaluate", exc)
                self._np = None
        res = [[] for _ in range(self.k)]
        for node in nodes:
            rs = [dist(p, node) for p in self.points]
            if self.cubic:
                rs = [r * r * r for r in rs]
            gs = [_cubic_vd(node, q, t) for q, t in self.gradients]
            for c in range(self.k):
                a = self.poly[c]
                res[c].append(sum(map(mul, self.w[c], rs)) + sum(map(mul, self.c[c], gs))
                              + a[0] + a[1] * node[0] + a[2] * node[1] + a[3] * node[2])
        return res


# ================================================================ partition of unity for large data sets
GLOBAL_COMFORT = 1500               # up to this many points one dense system is used (seconds with NumPy)
GLOBAL_COMFORT_PYTHON = 400         # without NumPy a dense system is slow (n^3 in pure Python)
LOCAL_TARGET = 250                  # points per patch (the same with and without NumPy: the same model either way)
OVERLAP = 1.6                       # a patch reaches 60 % beyond its cell
MIN_LOCAL = 24
MAX_LOCAL_FACTOR = 4


def wendland(r):
    """Wendland C2 weight (1 - r)^4 (4 r + 1) for r < 1, else 0 (r may be a number or a NumPy array)."""
    np = accel.np_or_none()
    if np is not None and hasattr(r, "shape"):
        q = np.clip(1.0 - r, 0.0, None)
        return q ** 4 * (4.0 * r + 1.0)
    return (1.0 - r) ** 4 * (4.0 * r + 1.0) if r < 1.0 else 0.0


def _cells(points, target):
    """Boxes (lo, hi) of the leaf cells of a median split of the points (at most `target` points per cell)."""
    lo0 = [min(p[i] for p in points) for i in range(3)]
    hi0 = [max(p[i] for p in points) for i in range(3)]
    leaves, stack = [], [(list(range(len(points))), lo0, hi0)]
    while stack:
        idx, lo, hi = stack.pop()
        axis = max(range(3), key=lambda a: hi[a] - lo[a])
        if len(idx) <= target or hi[axis] - lo[axis] <= 1e-12:
            leaves.append((lo, hi))
            continue
        idx.sort(key=lambda i: points[i][axis])
        mid = len(idx) // 2
        cut = 0.5 * (points[idx[mid - 1]][axis] + points[idx[mid]][axis])
        left_hi, right_lo = list(hi), list(lo)
        left_hi[axis], right_lo[axis] = cut, cut
        stack.append((idx[:mid], lo, left_hi))
        stack.append((idx[mid:], right_lo, hi))
    return leaves


class PartitionRBF:
    """Partition of unity RBF with the same interface as RBFSystem (k, n, evaluate, evaluate_many)."""

    def __init__(self, points, rhs_columns, smoothing=1e-3, progress=None, cancelled=None, target=None,
                 gradients=None, gradient_weight=1.0):
        if len(points) < 4:
            raise ValueError("At least 4 control points are needed for an implicit model.")
        np = accel.np_or_none()
        self.points = points
        self.n = len(points)
        self.k = len(rhs_columns)
        self._np = np
        target = target or LOCAL_TARGET
        cells = _cells(points, target)
        self.centers, self.halves, self.systems = [], [], []
        total = len(cells)
        for done, (lo, hi) in enumerate(cells):
            if cancelled and cancelled():
                raise Cancelled()
            centre = [(a + b) / 2.0 for a, b in zip(lo, hi, strict=False)]
            half = [max((b - a) / 2.0, 1e-9) * OVERLAP for a, b in zip(lo, hi, strict=False)]
            members = self._members(centre, half, target)
            if len(members) < min(MIN_LOCAL, self.n):                    # a sparse area: widen the patch
                for _ in range(12):
                    half = [h * 1.3 for h in half]
                    members = self._members(centre, half, target)
                    if len(members) >= min(MIN_LOCAL, self.n):
                        break
            local = None if gradients is None else [
                (q, t) for q, t in gradients if all(abs(q[a] - centre[a]) <= half[a] for a in range(3))]
            system = RBFSystem([points[i] for i in members], [[col[i] for i in members] for col in rhs_columns],
                               smoothing, None, cancelled, local, gradient_weight)
            self.centers.append(centre)
            self.halves.append(half)
            self.systems.append(system)
            if progress:
                progress((done + 1) / total)
        self._C = self._H = None
        if np is not None:
            self._C = np.asarray(self.centers, dtype=float)
            self._H = np.asarray(self.halves, dtype=float)

    @property
    def patches(self):
        return len(self.systems)

    def _members(self, centre, half, target):
        """Indices of the points inside the patch box; the nearest ones (box metric) when there are too many."""
        scored = []
        for i, p in enumerate(self.points):
            r = max(abs(p[0] - centre[0]) / half[0], abs(p[1] - centre[1]) / half[1], abs(p[2] - centre[2]) / half[2])
            if r <= 1.0:
                scored.append((r, i))
        cap = MAX_LOCAL_FACTOR * target
        if len(scored) > cap:
            scored = sorted(scored)[:cap]
        return [i for _, i in scored]

    # ------------------------------------------------------------ evaluation
    def evaluate(self, x, y, z):
        return [col[0] for col in self.evaluate_many([(x, y, z)])]

    def evaluate_many(self, nodes):
        """nodes: [(x, y, z)] -> K lists of values (one per field)."""
        if not nodes:
            return [[] for _ in range(self.k)]
        np = self._np
        if np is not None:
            try:
                out = self._evaluate_numpy(np, np.asarray(nodes, dtype=float))
                return [out[:, c].tolist() for c in range(self.k)]
            except Exception as exc:  # noqa: BLE001 - fallback: pure Python
                accel.note_fallback("partition RBF evaluate", exc)
                self._np = None
        return self._evaluate_python(nodes)

    def _evaluate_numpy(self, np, X):
        out = np.empty((len(X), self.k))
        chunk = max(1, 400000 // max(1, self.patches))
        for s in range(0, len(X), chunk):
            Xc = X[s:s + chunk]
            r = (np.abs(Xc[:, None, :] - self._C[None, :, :]) / self._H[None, :, :]).max(axis=2)    # (m, patches)
            w = wendland(r)
            total = w.sum(axis=1)
            outside = total <= 1e-12                                       # beyond every patch: widen around the nearest
            if outside.any():
                rmin = r[outside].min(axis=1, keepdims=True)
                w[outside] = wendland(r[outside] / (2.0 * np.maximum(rmin, 1e-9)))
                total = w.sum(axis=1)
            num = np.zeros((len(Xc), self.k))
            for j in np.nonzero((w > 0).any(axis=0))[0]:
                rows = np.nonzero(w[:, j] > 0)[0]
                vals = self.systems[j].evaluate_array(Xc[rows])
                num[rows] += w[rows, j, None] * vals
            out[s:s + chunk] = num / total[:, None]
        return out

    def _evaluate_python(self, nodes):
        res = [[] for _ in range(self.k)]
        for node in nodes:
            ws = []
            for c, h in zip(self.centers, self.halves, strict=False):
                r = max(abs(node[0] - c[0]) / h[0], abs(node[1] - c[1]) / h[1], abs(node[2] - c[2]) / h[2])
                ws.append(r)
            rmin = min(ws)
            weights = [wendland(r) for r in ws]
            total = sum(weights)
            if total <= 1e-12:                          # the same condition as in _evaluate_numpy
                scale = 2.0 * max(rmin, 1e-9)
                weights = [wendland(r / scale) for r in ws]
                total = sum(weights)
            acc = [0.0] * self.k
            for w, system in zip(weights, self.systems, strict=False):
                if w > 0.0:
                    vals = system.evaluate(*node)
                    for c in range(self.k):
                        acc[c] += w * vals[c]
            for c in range(self.k):
                res[c].append(acc[c] / total)
        return res


def make_rbf(points, rhs_columns, smoothing=1e-3, progress=None, cancelled=None, mode="auto", gradients=None,
             gradient_weight=1.0):
    """The RBF for the points: a dense RBFSystem for modest data, a PartitionRBF for large data.

    mode: 'global' (always dense), 'local' (always partition of unity), 'auto' (partition of unity above
    GLOBAL_COMFORT conditions). gradients / gradient_weight: see RBFSystem."""
    if mode not in ("auto", "global", "local"):
        raise ValueError("Unknown RBF mode: %r (allowed: auto, global, local)" % (mode,))
    limit = GLOBAL_COMFORT if accel.np_or_none() is not None else GLOBAL_COMFORT_PYTHON
    if mode == "local" or (mode == "auto" and len(points) + len(gradients or ()) > limit):
        return PartitionRBF(points, rhs_columns, smoothing, progress, cancelled, None, gradients, gradient_weight)
    return RBFSystem(points, rhs_columns, smoothing, progress, cancelled, gradients, gradient_weight)
