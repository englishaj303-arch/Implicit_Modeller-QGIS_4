"""Topographic surface from X/Y/Z points (IDW on a regular grid, pure Python)."""
import heapq
import math

from . import accel
from .util import Cancelled


def _build_tree(points, leaf=12):
    """2-D k-d tree of (x, y, z): (xmin, xmax, ymin, ymax, None, points) or (..., left, right)."""
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    box = (min(xs), max(xs), min(ys), max(ys))
    if len(points) <= leaf:
        return box + (None, points)
    axis = 0 if box[1] - box[0] >= box[3] - box[2] else 1
    points.sort(key=lambda p: p[axis])
    mid = len(points) // 2
    return box + (_build_tree(points[:mid], leaf), _build_tree(points[mid:], leaf))


def _gap(node, x, y):
    """Squared distance from (x, y) to the box of a tree node."""
    dx = node[0] - x if x < node[0] else (x - node[1] if x > node[1] else 0.0)
    dy = node[2] - y if y < node[2] else (y - node[3] if y > node[3] else 0.0)
    return dx * dx + dy * dy


class Topography:
    def __init__(self, xmin, ymin, dx, dy, nx, ny, z):
        self.xmin, self.ymin, self.dx, self.dy, self.nx, self.ny = xmin, ymin, dx, dy, nx, ny
        self.z = z  # z[j*nx+i]

    @classmethod
    def from_points(cls, points, max_cells=80, k=10, power=2.0, progress=None, cancelled=None):
        if len(points) < 3:
            raise ValueError("At least 3 valid points (X, Y, Z) are needed for the topography.")
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        xmin, xmax, ymin, ymax = min(xs), max(xs), min(ys), max(ys)
        w, h = xmax - xmin, ymax - ymin
        if w <= 0 or h <= 0:
            raise ValueError("The topography points lie on one line - a surface cannot be created.")
        if w >= h:
            nx = max_cells
            ny = max(2, int(round(max_cells * h / w)))
        else:
            ny = max_cells
            nx = max(2, int(round(max_cells * w / h)))
        dx, dy = w / (nx - 1), h / (ny - 1)
        if dx <= 0 or dy <= 0:
            raise ValueError("The topography extent is too small to create a grid.")
        kdtree = accel.kdtree_or_none()
        if kdtree is not None:
            try:
                zs = cls._grid_scipy(kdtree, points, (xmin, ymin, dx, dy, nx, ny), k, power, progress, cancelled)
                return cls(xmin, ymin, dx, dy, nx, ny, zs)
            except Cancelled:
                raise
            except Exception as exc:  # noqa: BLE001 - fallback: pure Python
                accel.note_fallback("topography", exc, "SciPy")
        tree = _build_tree(list(points))
        zs = []
        for j in range(ny):
            if cancelled and cancelled():
                raise Cancelled()
            y = ymin + j * dy
            for i in range(nx):
                zs.append(cls._idw(xmin + i * dx, y, tree, k, power))
            if progress:
                progress((j + 1) / ny)
        return cls(xmin, ymin, dx, dy, nx, ny, zs)

    @staticmethod
    def _idw(x, y, tree, k, power):
        """IDW of the k nearest points (exact; equal distances are ordered by the elevation)."""
        best = []                        # max-heap of the k smallest (d2, z), stored negated
        stack = [(0.0, tree)]
        while stack:
            gap, node = stack.pop()
            if len(best) == k and gap > -best[0][0]:
                continue                 # the whole box is farther than the k-th point found
            if node[4] is None:
                for p in node[5]:
                    item = (-((p[0] - x) ** 2 + (p[1] - y) ** 2), -p[2])
                    if len(best) < k:
                        heapq.heappush(best, item)
                    elif item > best[0]:
                        heapq.heapreplace(best, item)
                continue
            near, far = ((_gap(child, x, y), child) for child in (node[4], node[5]))
            if near[0] > far[0]:
                near, far = far, near
            stack.append(far)
            stack.append(near)           # searched first
        d2 = sorted((-d, -z) for d, z in best)
        if d2[0][0] < 1e-12:
            return d2[0][1]
        sw = swz = 0.0
        for d, z in d2:
            wgt = 1.0 / (d ** (power / 2.0))
            sw += wgt
            swz += wgt * z
        return swz / sw

    @staticmethod
    def _grid_scipy(kdtree, points, grid, k, power, progress, cancelled):
        """The same values as _idw, row by row with a k-d tree (NumPy is present whenever SciPy is used)."""
        np = accel.np_or_none()
        xmin, ymin, dx, dy, nx, ny = grid
        P = np.asarray(points, dtype=float)
        tree = kdtree(P[:, :2])
        n = len(P)
        k = min(k, n)
        m = min(n, k + 8)                       # spare neighbours, so that equal distances are ordered as in _idw
        xs = xmin + np.arange(nx) * dx
        zs = []
        for j in range(ny):
            if cancelled and cancelled():
                raise Cancelled()
            y = ymin + j * dy
            idx = tree.query(np.column_stack((xs, np.full(nx, y))), k=m)[1].reshape(nx, m)
            d2 = (P[idx, 0] - xs[:, None]) ** 2 + (P[idx, 1] - y) ** 2
            pz = P[idx, 2]
            order = np.lexsort((pz, d2), axis=-1)
            d2, pz = np.take_along_axis(d2, order, 1), np.take_along_axis(pz, order, 1)
            if m < n:                           # more ties than spare neighbours: order all points (regular data)
                for i in np.nonzero(d2[:, k - 1] >= d2[:, -1] * (1.0 - 1e-12))[0]:
                    every = (P[:, 0] - xs[i]) ** 2 + (P[:, 1] - y) ** 2
                    first = np.lexsort((P[:, 2], every))[:k]
                    d2[i, :k], pz[i, :k] = every[first], P[first, 2]
            d2, pz = d2[:, :k], pz[:, :k]
            exact = d2[:, 0] < 1e-12
            wgt = 1.0 / np.where(d2 < 1e-12, 1.0, d2) ** (power / 2.0)
            sw, swz = np.zeros(nx), np.zeros(nx)
            for c in range(k):                  # the same order of additions as in pure Python
                sw += wgt[:, c]
                swz += wgt[:, c] * pz[:, c]
            zs.extend(np.where(exact, pz[:, 0], swz / sw).tolist())
            if progress:
                progress((j + 1) / ny)
        return zs

    # ---------- queries ---------------------------------------------------
    def height_at(self, x, y):
        fx = (x - self.xmin) / self.dx
        fy = (y - self.ymin) / self.dy
        fx = min(max(fx, 0.0), self.nx - 1.0)
        fy = min(max(fy, 0.0), self.ny - 1.0)
        i, j = min(int(fx), self.nx - 2), min(int(fy), self.ny - 2)
        tx, ty = fx - i, fy - j
        z = self.z
        a, b = z[j * self.nx + i], z[j * self.nx + i + 1]
        c, d = z[(j + 1) * self.nx + i], z[(j + 1) * self.nx + i + 1]
        return (a * (1 - tx) + b * tx) * (1 - ty) + (c * (1 - tx) + d * tx) * ty

    def bounds(self):
        return (self.xmin, self.xmin + self.dx * (self.nx - 1),
                self.ymin, self.ymin + self.dy * (self.ny - 1), min(self.z), max(self.z))

    def to_mesh(self, step=1):
        """Triangle mesh; step > 1 takes every step-th node (coarse LOD used while rotating)."""
        ix = list(range(0, self.nx, step))
        jy = list(range(0, self.ny, step))
        if ix[-1] != self.nx - 1:
            ix.append(self.nx - 1)
        if jy[-1] != self.ny - 1:
            jy.append(self.ny - 1)
        verts = [(self.xmin + i * self.dx, self.ymin + j * self.dy, self.z[j * self.nx + i]) for j in jy for i in ix]
        w = len(ix)
        tris = []
        for r in range(len(jy) - 1):
            for c in range(w - 1):
                a = r * w + c
                b, e, d = a + 1, a + w, a + w + 1
                tris.append((a, b, d))
                tris.append((a, d, e))
        return verts, tris


def _grid_from_values(cls, xmin, ymin, dx, dy, nx, ny, z):
    """Topography from a ready-made grid (DEM). NaN = no data; missing cells are filled with the neighbour average."""
    if nx < 2 or ny < 2 or len(z) != nx * ny:
        raise ValueError("Invalid DEM grid size.")
    z = [v if math.isfinite(v) else float("nan") for v in z]      # inf is treated as a missing value
    valid = sum(1 for v in z if v == v)
    if valid < 4 or valid < 0.2 * len(z):
        raise ValueError("The DEM contains too few valid values (%d of %d cells)." % (valid, len(z)))
    for _ in range(max(nx, ny)):
        fill = {}
        for i, v in enumerate(z):
            if v == v:
                continue
            r, c = divmod(i, nx)
            acc = [z[rr * nx + cc] for rr in (r - 1, r, r + 1) for cc in (c - 1, c, c + 1)
                   if 0 <= rr < ny and 0 <= cc < nx and z[rr * nx + cc] == z[rr * nx + cc]]
            if acc:
                fill[i] = sum(acc) / len(acc)
        if not fill:
            break
        for i, v in fill.items():
            z[i] = v
    return cls(xmin, ymin, dx, dy, nx, ny, z)


Topography.from_grid = classmethod(_grid_from_values)
