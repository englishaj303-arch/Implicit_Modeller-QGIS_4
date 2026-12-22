"""Coordinate transformation of table rows, point lists and raster grids with a callback (no QGIS in here).

`fn(x, y)` returns (x2, y2) or None when the point cannot be transformed. The GUI supplies a function built on
QgsCoordinateTransform; the tests supply simple ones."""
import math

from .util import to_float


def transform_rows(rows, ix, iy, fn):
    """Rows with the X / Y columns (positions ix, iy) transformed: (rows, failed).

    A row whose X or Y is not a number is left as it is (the loaders count it as invalid later); a point that cannot
    be transformed gets None in both columns (so it is counted as invalid as well) and is added to `failed`."""
    out, failed = [], 0
    for r in rows:
        x, y = to_float(r[ix]), to_float(r[iy])
        if x is None or y is None:
            out.append(r)
            continue
        res = fn(x, y)
        new = list(r)
        if res is None or not (math.isfinite(res[0]) and math.isfinite(res[1])):
            new[ix] = new[iy] = None
            failed += 1
        else:
            new[ix], new[iy] = res
        out.append(tuple(new))
    return out, failed


def reproject_grid(bbox, cells, to_source, sample):
    """A regular grid in the target CRS filled from a raster in another CRS.

    bbox: (xmin, xmax, ymin, ymax) of the raster in the target CRS; cells: number of nodes along the longer side;
    to_source(x, y) -> (xs, ys) or None; sample(xs, ys) -> value or None (outside / no data).
    Returns (x0, y0, dx, dy, nx, ny, z) with z row by row from the bottom (nan = no data), x0 / y0 the first node."""
    xmin, xmax, ymin, ymax = bbox
    w, h = xmax - xmin, ymax - ymin
    if not (w > 0 and h > 0 and cells >= 2):
        raise ValueError("The raster has an empty extent after the transformation.")
    if w >= h:
        nx, ny = cells, max(2, int(round(cells * h / w)))
    else:
        nx, ny = max(2, int(round(cells * w / h))), cells
    dx, dy = w / nx, h / ny
    z = [float("nan")] * (nx * ny)
    for r in range(ny):
        y = ymin + (r + 0.5) * dy
        for c in range(nx):
            src = to_source(xmin + (c + 0.5) * dx, y)
            if src is None:
                continue
            v = sample(src[0], src[1])
            if v is not None and math.isfinite(v):
                z[r * nx + c] = v
    return xmin + dx / 2, ymin + dy / 2, dx, dy, nx, ny, z
