"""Radial basis functions (linear kernel phi(r)=r + linear polynomial).

Two implementations of the same mathematics:
  * NumPy (if available and enabled): np.linalg.solve + vectorised evaluation,
  * pure Python: Gaussian elimination with pivoting (fallback, no dependencies).
One factorisation serves several right-hand sides (several implicit fields).
"""
from math import dist
from operator import mul

from . import accel
from .util import Cancelled


class RBFSystem:
    def __init__(self, points, rhs_columns, smoothing=1e-3, progress=None, cancelled=None):
        """points: [(x,y,z)] (normalised recommended), rhs_columns: K lists of values."""
        if len(points) < 4:
            raise ValueError("At least 4 control points are needed for an implicit model.")
        self.points = points
        self.n = len(points)
        self.k = len(rhs_columns)
        self._np = None
        np = accel.np_or_none()
        if np is not None:
            try:
                self._solve_numpy(np, rhs_columns, smoothing)
                if progress:
                    progress(1.0)
                return
            except Cancelled:
                raise
            except Exception as exc:  # noqa: BLE001 - fallback: pure Python
                accel.note_fallback("RBF", exc)
                self._np = None
        self._solve_python(rhs_columns, smoothing, progress, cancelled)

    # ------------------------------------------------------------ NumPy
    def _solve_numpy(self, np, rhs_columns, smoothing):
        n, k = self.n, self.k
        P = np.asarray(self.points, dtype=float)
        A = np.zeros((n + 4, n + 4))
        for i in range(n):                                  # row by row: low memory
            A[i, :n] = np.sqrt(((P - P[i]) ** 2).sum(axis=1))
        A[np.arange(n), np.arange(n)] += smoothing
        A[:n, n] = 1.0
        A[:n, n + 1:] = P
        A[n:, :n] = A[:n, n:].T
        B = np.zeros((n + 4, k))
        B[:n, :] = np.asarray(rhs_columns, dtype=float).T
        sol = np.linalg.solve(A, B)
        if not np.all(np.isfinite(sol)):
            raise ValueError("non-finite solution")
        self._np = np
        self._P = P
        self._W = sol[:n, :]
        self._poly = sol[n:, :]
        self.w = [self._W[:, c].tolist() for c in range(k)]
        self.poly = [self._poly[:, c].tolist() for c in range(k)]

    # ------------------------------------------------------------ pure Python
    def _solve_python(self, rhs_columns, smoothing, progress, cancelled):
        points, n, k = self.points, self.n, self.k
        m = n + 4
        A = []
        for i in range(n):
            pi = points[i]
            row = [dist(pi, pj) for pj in points]
            row[i] += smoothing
            row += [1.0, pi[0], pi[1], pi[2]]
            row += [rhs_columns[c][i] for c in range(k)]
            A.append(row)
        for q in range(4):
            row = [0.0] * (m + k)
            for i in range(n):
                row[i] = 1.0 if q == 0 else points[i][q - 1]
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
        self.poly = [s[n:] for s in sol]

    # ------------------------------------------------------------ evaluation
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
                X = np.asarray(nodes, dtype=float)
                chunk = max(1, 3_000_000 // (self.n * 3))
                out = np.empty((len(X), self.k))
                for s in range(0, len(X), chunk):
                    Xc = X[s:s + chunk]
                    D = np.sqrt(((Xc[:, None, :] - self._P[None, :, :]) ** 2).sum(axis=2))
                    out[s:s + chunk] = D @ self._W + self._poly[0] + Xc @ self._poly[1:4]
                return [out[:, c].tolist() for c in range(self.k)]
            except Exception as exc:  # noqa: BLE001
                accel.note_fallback("RBF evaluate", exc)
                self._np = None
        res = [[] for _ in range(self.k)]
        for node in nodes:
            rs = [dist(p, node) for p in self.points]
            for c in range(self.k):
                a = self.poly[c]
                res[c].append(sum(map(mul, self.w[c], rs)) + a[0] + a[1] * node[0] + a[2] * node[1] + a[3] * node[2])
        return res
