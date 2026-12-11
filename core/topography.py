"""Topographic surface from X/Y/Z points (IDW on a regular grid, pure Python)."""
import heapq
import math

from .util import Cancelled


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
        # spatial index
        cs = math.sqrt(w * h / max(1, len(points))) * 2.0 or max(w, h) / 10.0
        buckets = {}
        for p in points:
            buckets.setdefault((int((p[0] - xmin) // cs), int((p[1] - ymin) // cs)), []).append(p)
        rmax = 1 + max(max(k[0] for k in buckets), max(k[1] for k in buckets))       # rings beyond this are empty
        zs = []
        for j in range(ny):
            if cancelled and cancelled():
                raise Cancelled()
            y = ymin + j * dy
            for i in range(nx):
                x = xmin + i * dx
                zs.append(cls._idw(x, y, buckets, cs, xmin, ymin, k, power, points, rmax))
            if progress:
                progress((j + 1) / ny)
        return cls(xmin, ymin, dx, dy, nx, ny, zs)

    @staticmethod
    def _idw(x, y, buckets, cs, xmin, ymin, k, power, points, rmax=200):
        total = len(points)
        bi, bj = int((x - xmin) // cs), int((y - ymin) // cs)
        cand = list(buckets.get((bi, bj), ()))
        r = 0
        while len(cand) < min(k, total) and r < rmax:
            r += 1
            for ii in range(bi - r, bi + r + 1):                 # only the new ring of buckets
                edge = abs(ii - bi) == r
                for jj in (range(bj - r, bj + r + 1) if edge else (bj - r, bj + r)):
                    cand.extend(buckets.get((ii, jj), ()))
        if len(cand) < min(k, total):          # not enough points found: search all of them
            cand = points
        d2 = heapq.nsmallest(k, [((p[0] - x) ** 2 + (p[1] - y) ** 2, p[2]) for p in cand])
        if d2[0][0] < 1e-12:
            return d2[0][1]
        sw = swz = 0.0
        for d, z in d2:
            wgt = 1.0 / (d ** (power / 2.0))
            sw += wgt
            swz += wgt * z
        return swz / sw

    # ---------- dotazy ---------------------------------------------------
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
