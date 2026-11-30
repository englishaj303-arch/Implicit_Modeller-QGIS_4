"""Topografický povrch z bodů X/Y/Z (IDW na pravidelné mřížce, čistý Python)."""
import math

from .util import Cancelled


class Topography:
    def __init__(self, xmin, ymin, dx, dy, nx, ny, z):
        self.xmin, self.ymin, self.dx, self.dy, self.nx, self.ny = xmin, ymin, dx, dy, nx, ny
        self.z = z  # z[j*nx+i]

    @classmethod
    def from_points(cls, points, max_cells=80, k=10, power=2.0, progress=None, cancelled=None):
        if len(points) < 3:
            raise ValueError("Pro topografii je potřeba alespoň 3 platné body (X, Y, Z).")
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        xmin, xmax, ymin, ymax = min(xs), max(xs), min(ys), max(ys)
        w, h = xmax - xmin, ymax - ymin
        if w <= 0 or h <= 0:
            raise ValueError("Body topografie leží na jedné přímce – nelze vytvořit povrch.")
        if w >= h:
            nx = max_cells
            ny = max(2, int(round(max_cells * h / w)))
        else:
            ny = max_cells
            nx = max(2, int(round(max_cells * w / h)))
        dx, dy = w / (nx - 1), h / (ny - 1)
        if dx <= 0 or dy <= 0:
            raise ValueError("Rozsah topografie je příliš malý pro vytvoření mřížky.")
        # prostorový index
        cs = math.sqrt(w * h / max(1, len(points))) * 2.0 or max(w, h) / 10.0
        buckets = {}
        for p in points:
            buckets.setdefault((int((p[0] - xmin) // cs), int((p[1] - ymin) // cs)), []).append(p)
        zs = []
        for j in range(ny):
            if cancelled and cancelled():
                raise Cancelled()
            y = ymin + j * dy
            for i in range(nx):
                x = xmin + i * dx
                zs.append(cls._idw(x, y, buckets, cs, xmin, ymin, k, power, points))
            if progress:
                progress((j + 1) / ny)
        return cls(xmin, ymin, dx, dy, nx, ny, zs)

    @staticmethod
    def _idw(x, y, buckets, cs, xmin, ymin, k, power, points):
        total = len(points)
        bi, bj = int((x - xmin) // cs), int((y - ymin) // cs)
        r = 1
        cand = []
        while True:
            cand = []
            for ii in range(bi - r, bi + r + 1):
                for jj in range(bj - r, bj + r + 1):
                    cand.extend(buckets.get((ii, jj), ()))
            if len(cand) >= k or len(cand) >= total or r > 200:
                break
            r += 1
        if len(cand) < min(k, total):          # řídká data: záloha = prohledat všechny body
            cand = points
        d2 = sorted(((p[0] - x) ** 2 + (p[1] - y) ** 2, p[2]) for p in cand)[:k]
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

    def to_mesh(self):
        verts = []
        for j in range(self.ny):
            for i in range(self.nx):
                verts.append((self.xmin + i * self.dx, self.ymin + j * self.dy, self.z[j * self.nx + i]))
        tris = []
        for j in range(self.ny - 1):
            for i in range(self.nx - 1):
                a = j * self.nx + i
                b, c, d = a + 1, a + self.nx, a + self.nx + 1
                tris.append((a, b, d))
                tris.append((a, d, c))
        return verts, tris


def _grid_from_values(cls, xmin, ymin, dx, dy, nx, ny, z):
    """Topografie z hotové mřížky (DEM). NaN = bez dat; chybějící buňky se vyplní průměrem sousedů."""
    if nx < 2 or ny < 2 or len(z) != nx * ny:
        raise ValueError("Neplatná velikost mřížky DEM.")
    z = [v if math.isfinite(v) else float("nan") for v in z]      # inf se bere jako chybějící hodnota
    valid = sum(1 for v in z if v == v)
    if valid < 4 or valid < 0.2 * len(z):
        raise ValueError("DEM obsahuje příliš málo platných hodnot (%d z %d buněk)." % (valid, len(z)))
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
