"""Block model: grid definition, column-oriented storage, topography clipping, display geometry,
resource summary and CSV export. Pure Python (no NumPy needed)."""
import bisect
import csv
import math
from dataclasses import dataclass, field

from . import classification

MAX_BLOCKS = 2_000_000
MAX_SUB_POINTS = 5_000_000      # cap on sample points (blocks x sub^3) so sub-sampling cannot exhaust memory


@dataclass(frozen=True)
class BlockGridSpec:
    """Block grid, optionally rotated. (origin_x, origin_y, origin_z) is the CENTRE of block (0, 0, 0).

    azimuth: strike of the grid (degrees clockwise from north, right-hand rule), the direction of the local Y axis.
    dip: inclination of the local X axis below the horizontal, towards azimuth + 90 (0 to 90). Z is normal to the
    X-Y plane. With azimuth = dip = 0 the axes are east, north, up."""

    origin_x: float
    origin_y: float
    origin_z: float
    dx: float
    dy: float
    dz: float
    nx: int
    ny: int
    nz: int
    azimuth: float = 0.0
    dip: float = 0.0

    @property
    def rotated(self):
        return self.azimuth % 360.0 != 0.0 or self.dip != 0.0

    def axes(self):
        """Unit vectors of the local X (down dip), Y (along strike) and Z axes."""
        if not self.rotated:
            return (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)
        a, d = math.radians(self.azimuth), math.radians(self.dip)
        sa, ca, sd, cd = math.sin(a), math.cos(a), math.sin(d), math.cos(d)
        return (ca * cd, -sa * cd, -sd), (sa, ca, 0.0), (ca * sd, -sa * sd, cd)

    def world(self, u, v, w):
        """World point of the local offsets (u, v, w) from the origin."""
        if not self.rotated:
            return (self.origin_x + u, self.origin_y + v, self.origin_z + w)
        x, y, z = self.axes()
        return (self.origin_x + u * x[0] + v * y[0] + w * z[0], self.origin_y + u * x[1] + v * y[1] + w * z[1],
                self.origin_z + u * x[2] + v * y[2] + w * z[2])

    def corners(self, ix, iy, iz):
        """The 8 corners of a block; bit 0 of the index = +X face, bit 1 = +Y, bit 2 = +Z."""
        return [self.world((ix + i - 0.5) * self.dx, (iy + j - 0.5) * self.dy, (iz + k - 0.5) * self.dz)
                for k in (0, 1) for j in (0, 1) for i in (0, 1)]

    @property
    def total_blocks(self):
        return self.nx * self.ny * self.nz

    @property
    def block_volume(self):
        return self.dx * self.dy * self.dz

    def validate(self, max_blocks=MAX_BLOCKS):
        values = (self.origin_x, self.origin_y, self.origin_z, self.dx, self.dy, self.dz)
        if not all(math.isfinite(v) for v in values):
            raise ValueError("The grid origin and block size must be finite numbers.")
        if self.dx <= 0 or self.dy <= 0 or self.dz <= 0:
            raise ValueError("Block dimensions (dX, dY, dZ) must be positive.")
        if not all(isinstance(n, int) and not isinstance(n, bool) for n in (self.nx, self.ny, self.nz)):
            raise ValueError("Block counts (nX, nY, nZ) must be whole numbers.")
        if self.nx <= 0 or self.ny <= 0 or self.nz <= 0:
            raise ValueError("Block counts (nX, nY, nZ) must be positive.")
        if not (math.isfinite(self.azimuth) and math.isfinite(self.dip) and 0.0 <= self.dip <= 90.0):
            raise ValueError("The grid rotation needs a finite azimuth and a dip from 0 to 90 degrees.")
        if self.total_blocks > max_blocks:
            raise ValueError("Grid size (%s blocks) exceeds the limit (%s). Increase the block size or reduce "
                             "the extent." % (format(self.total_blocks, ","), format(max_blocks, ",")))

    # ---- indexing: idx = iz * (nx * ny) + iy * nx + ix
    def index(self, ix, iy, iz):
        return iz * (self.nx * self.ny) + iy * self.nx + ix

    def ijk(self, idx):
        iz, rest = divmod(idx, self.nx * self.ny)
        iy, ix = divmod(rest, self.nx)
        return ix, iy, iz

    def center(self, ix, iy, iz):
        return self.world(ix * self.dx, iy * self.dy, iz * self.dz)

    def bounds(self):
        """(xmin, xmax, ymin, ymax, zmin, zmax) of the outer faces of the grid (world axes)."""
        if self.rotated:
            pts = [self.world(i * self.dx - self.dx / 2, j * self.dy - self.dy / 2, k * self.dz - self.dz / 2)
                   for k in (0, self.nz) for j in (0, self.ny) for i in (0, self.nx)]
            return tuple(f(p[q] for p in pts) for q in range(3) for f in (min, max))
        x0 = self.origin_x - self.dx / 2
        y0 = self.origin_y - self.dy / 2
        z0 = self.origin_z - self.dz / 2
        return (x0, x0 + self.nx * self.dx, y0, y0 + self.ny * self.dy, z0, z0 + self.nz * self.dz)


@dataclass
class BlockModel:
    """Column storage: attributes[name] is a flat list of length nx*ny*nz (no per-block objects)."""

    name: str
    grid: BlockGridSpec
    attributes: dict = field(default_factory=dict)
    meta: dict = field(default_factory=dict)       # grade attribute -> classification.Support (data of the estimate)
    sub: object = None                             # subblocks.SubBlocks after sub-blocking
    masked: bool = False                           # a topography mask has been applied
    clipped: bool = False                          # blocks were removed by a clip

    @classmethod
    def create(cls, name, grid, density=2.7, max_blocks=MAX_BLOCKS):
        grid.validate(max_blocks)
        n = grid.total_blocks
        model = cls(name, grid)
        model.attributes = {
            "active": [True] * n,             # False = air block above the topography
            "lithology": [""] * n,
            "domain": [""] * n,
            "volume_fraction": [1.0] * n,     # fraction of the block below the topography
            "density": [float(density)] * n,
            "tonnage": [grid.block_volume * density] * n,
        }
        return model

    def numeric_attributes(self):
        """Names of numeric (float/int) attribute columns."""
        names = []
        for key, col in self.attributes.items():
            if key == "active":
                continue
            for v in col:
                if v is None:
                    continue
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    names.append(key)
                break
        return names

    def active_count(self):
        return sum(1 for a in self.attributes["active"] if a)


def fit_grid_to_bounds(bounds, dx, dy, dz, padding_blocks=0.5, max_blocks=MAX_BLOCKS, azimuth=0.0, dip=0.0,
                       points=None):
    """A grid covering the bounds (xmin, xmax, ...) or, for a rotated grid, the points (default: the corners of the
    bounds) measured along its axes."""
    if not all(math.isfinite(v) and v > 0 for v in (dx, dy, dz)):
        raise ValueError("Block dimensions (dX, dY, dZ) must be positive.")
    frame = BlockGridSpec(0.0, 0.0, 0.0, dx, dy, dz, 1, 1, 1, azimuth, dip)
    if frame.rotated:
        source = points or [(x, y, z) for x in bounds[0:2] for y in bounds[2:4] for z in bounds[4:6]]
        ref = (bounds[0], bounds[2], bounds[4])
        axes = frame.axes()
        local = [[sum((p[q] - ref[q]) * axis[q] for q in range(3)) for axis in axes] for p in source]
        bounds = tuple(f(p[q] for p in local) for q in range(3) for f in (min, max))
    x0, x1, y0, y1, z0, z1 = bounds
    x0, x1 = x0 - padding_blocks * dx, x1 + padding_blocks * dx
    y0, y1 = y0 - padding_blocks * dy, y1 + padding_blocks * dy
    z0, z1 = z0 - padding_blocks * dz, z1 + padding_blocks * dz
    nx = max(1, math.ceil((x1 - x0) / dx - 1e-9))
    ny = max(1, math.ceil((y1 - y0) / dy - 1e-9))
    nz = max(1, math.ceil((z1 - z0) / dz - 1e-9))
    origin = (x0 + dx / 2, y0 + dy / 2, z0 + dz / 2)
    if frame.rotated:
        origin = tuple(ref[q] + sum(o * axis[q] for o, axis in zip(origin, axes, strict=True)) for q in range(3))
    grid = BlockGridSpec(*origin, dx, dy, dz, nx, ny, nz, azimuth, dip)
    grid.validate(max_blocks)
    return grid


def apply_topography_mask(model, height_fn):
    """Marks blocks whose centre is above the topography as inactive (air blocks) and stores in volume_fraction the
    share of every remaining block that lies below it (exact along vertical columns; sampled for a dipping grid).
    height_fn(x, y) -> elevation."""
    g = model.grid
    active = model.attributes["active"]
    frac = model.attributes["volume_fraction"]
    if g.dip:
        offs = [(k + 0.5) / 5 - 0.5 for k in range(5)]
        for idx in range(g.total_blocks):
            ix, iy, iz = g.ijk(idx)
            centre = g.center(ix, iy, iz)
            active[idx] = centre[2] <= height_fn(centre[0], centre[1])
            frac[idx] = 0.0
            if not active[idx]:
                continue
            corners = g.corners(ix, iy, iz)
            if all(p[2] <= height_fn(p[0], p[1]) for p in corners):
                frac[idx] = 1.0
                continue
            inside = 0
            for a in offs:
                for b in offs:
                    for c in offs:
                        x, y, z = g.world((ix + a) * g.dx, (iy + b) * g.dy, (iz + c) * g.dz)
                        inside += z <= height_fn(x, y)
            frac[idx] = inside / 125.0
    else:
        for iy in range(g.ny):
            for ix in range(g.nx):
                x, y, _z = g.center(ix, iy, 0)
                zt = height_fn(x, y)
                for iz in range(g.nz):
                    zc = g.origin_z + iz * g.dz
                    idx = iz * (g.nx * g.ny) + iy * g.nx + ix
                    below = min(1.0, max(0.0, (zt - (zc - g.dz / 2)) / g.dz))
                    active[idx] = zc <= zt
                    frac[idx] = below if zc <= zt else 0.0
    model.masked = True
    update_tonnage(model)


def update_tonnage(model, density=None):
    """tonnage = block volume x volume fraction x density for active blocks, else 0.
    When density is given it replaces the density of all blocks."""
    vol = model.grid.block_volume
    a = model.attributes
    if density is not None:
        a["density"] = [float(density)] * len(a["active"])
    a["tonnage"] = [vol * f * d if act else 0.0 for act, f, d in zip(a["active"], a["volume_fraction"], a["density"], strict=False)]


def compute_visible(model, active_only=True, attr=None, vmin=None, vmax=None, slice_axis=None, slice_index=0):
    """Boolean mask of the blocks to display: active filter, numeric cut-off on `attr`, optional slice
    (slice_axis 'x' / 'y' / 'z' = one plane of blocks at slice_index)."""
    g = model.grid
    n = g.total_blocks
    vis = list(model.attributes["active"]) if active_only else [True] * n
    if attr is not None and (vmin is not None or vmax is not None):
        col = model.attributes.get(attr)
        if col is None:
            raise ValueError("Unknown block attribute: %s" % attr)
        for i, v in enumerate(col):
            if not vis[i]:
                continue
            if v is None or isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
                vis[i] = False
            elif (vmin is not None and v < vmin) or (vmax is not None and v > vmax):
                vis[i] = False
    if slice_axis in ("x", "y", "z"):
        keep = [False] * n
        nxy = g.nx * g.ny
        if slice_axis == "z":
            iz = min(max(0, slice_index), g.nz - 1)
            for i in range(iz * nxy, (iz + 1) * nxy):
                keep[i] = vis[i]
        elif slice_axis == "y":
            iy = min(max(0, slice_index), g.ny - 1)
            for iz in range(g.nz):
                base = iz * nxy + iy * g.nx
                for i in range(base, base + g.nx):
                    keep[i] = vis[i]
        else:
            ix = min(max(0, slice_index), g.nx - 1)
            for iz in range(g.nz):
                for iy in range(g.ny):
                    i = iz * nxy + iy * g.nx + ix
                    keep[i] = vis[i]
        vis = keep
    return vis


def build_display_mesh(model, visible, colors, wireframe=False, leaf_color=None):
    """Outer-shell geometry: a face is emitted only when its neighbour is outside the grid, hidden or
    filtered out, so interior faces between visible blocks are never drawn.

    Returns dict(verts, tris, tri_colors, segs, faces). For wireframe=True, tris is empty and segs holds
    the (deduplicated) edges of the outer faces. With sub-blocks, visible / colors are per parent block and
    leaf_color(leaf labels) may give a sub-block its own colour (None = the colour of the parent)."""
    g = model.grid
    if model.sub:
        return _sub_display_mesh(model, visible, colors, wireframe, leaf_color)
    nx, ny, nz = g.nx, g.ny, g.nz
    nxy = nx * ny
    verts, vmap = [], {}

    def corner(i, j, k):
        key = (k * (ny + 1) + j) * (nx + 1) + i
        v = vmap.get(key)
        if v is None:
            v = len(verts)
            verts.append(g.world((i - 0.5) * g.dx, (j - 0.5) * g.dy, (k - 0.5) * g.dz))
            vmap[key] = v
        return v

    quads = []
    for idx in range(nx * ny * nz):
        if not visible[idx]:
            continue
        iz, rest = divmod(idx, nxy)
        iy, ix = divmod(rest, nx)
        rgb = colors[idx]
        if ix == 0 or not visible[idx - 1]:
            quads.append(((ix, iy, iz), (ix, iy + 1, iz), (ix, iy + 1, iz + 1), (ix, iy, iz + 1), rgb))
        if ix == nx - 1 or not visible[idx + 1]:
            a = ix + 1
            quads.append(((a, iy, iz), (a, iy + 1, iz), (a, iy + 1, iz + 1), (a, iy, iz + 1), rgb))
        if iy == 0 or not visible[idx - nx]:
            quads.append(((ix, iy, iz), (ix + 1, iy, iz), (ix + 1, iy, iz + 1), (ix, iy, iz + 1), rgb))
        if iy == ny - 1 or not visible[idx + nx]:
            b = iy + 1
            quads.append(((ix, b, iz), (ix + 1, b, iz), (ix + 1, b, iz + 1), (ix, b, iz + 1), rgb))
        if iz == 0 or not visible[idx - nxy]:
            quads.append(((ix, iy, iz), (ix + 1, iy, iz), (ix + 1, iy + 1, iz), (ix, iy + 1, iz), rgb))
        if iz == nz - 1 or not visible[idx + nxy]:
            c = iz + 1
            quads.append(((ix, iy, c), (ix + 1, iy, c), (ix + 1, iy + 1, c), (ix, iy + 1, c), rgb))
    tris, tri_colors, segs = [], [], []
    if wireframe:
        seen = set()
        for q in quads:
            ids = [corner(*c) for c in q[:4]]
            for a, b in zip(ids, ids[1:] + ids[:1], strict=False):
                key = (a, b) if a < b else (b, a)
                if key not in seen:
                    seen.add(key)
                    segs.append((verts[a], verts[b], (40, 40, 40)))
    else:
        for q in quads:
            a, b, c, d = [corner(*p) for p in q[:4]]
            tris.append((a, b, c))
            tris.append((a, c, d))
            tri_colors.append(q[4])
            tri_colors.append(q[4])
    return {"verts": verts if not wireframe else [], "tris": tris, "tri_colors": tri_colors, "segs": segs,
            "faces": len(quads)}


_FACES = ((0, 2, 6, 4), (1, 3, 7, 5), (0, 1, 5, 4), (2, 3, 7, 6), (0, 1, 3, 2), (4, 5, 7, 6))   # -X +X -Y +Y -Z +Z
_STEPS = ((-1, 0, 0), (1, 0, 0), (0, -1, 0), (0, 1, 0), (0, 0, -1), (0, 0, 1))


def _sub_display_mesh(model, visible, colors, wireframe, leaf_color):
    """Faces of the visible sub-blocks that are not covered by a visible neighbour of the same or a larger size."""
    g, sub = model.grid, model.sub
    F = sub.size
    present = {(i, x, y, z, s) for i, (x, y, z, s, _labels) in sub.leaves() if visible[i]}

    def covered(ix, iy, iz, x, y, z, size):
        ix, x = ix + x // F, x % F                      # may step into the neighbouring block
        iy, y = iy + y // F, y % F
        iz, z = iz + z // F, z % F
        if not (0 <= ix < g.nx and 0 <= iy < g.ny and 0 <= iz < g.nz):
            return False
        i = g.index(ix, iy, iz)
        while size <= F:
            if (i, x - x % size, y - y % size, z - z % size, size) in present:
                return True
            size *= 2
        return False

    verts, vmap, quads = [], {}, []
    for i, leaf in sub.leaves():
        if not visible[i]:
            continue
        x, y, z, s, labels = leaf
        ix, iy, iz = g.ijk(i)
        rgb = (leaf_color(labels) if leaf_color else None) or colors[i]
        for face, (dx, dy, dz) in zip(_FACES, _STEPS, strict=True):
            if covered(ix, iy, iz, x + dx * s, y + dy * s, z + dz * s, s):
                continue
            ids = []
            for bits in face:
                key = (ix * F + x + s * (bits & 1), iy * F + y + s * (bits >> 1 & 1),
                       iz * F + z + s * (bits >> 2 & 1))
                if key not in vmap:
                    vmap[key] = len(verts)
                    verts.append(g.world((key[0] / F - 0.5) * g.dx, (key[1] / F - 0.5) * g.dy,
                                         (key[2] / F - 0.5) * g.dz))
                ids.append(vmap[key])
            quads.append((ids, rgb))
    tris, tri_colors, segs, seen = [], [], [], set()
    for (a, b, c, d), rgb in quads:
        if wireframe:
            for p, q in ((a, b), (b, c), (c, d), (d, a)):
                key = (p, q) if p < q else (q, p)
                if key not in seen:
                    seen.add(key)
                    segs.append((verts[p], verts[q], (40, 40, 40)))
        else:
            tris += [(a, b, c), (a, c, d)]
            tri_colors += [rgb, rgb]
    return {"verts": verts if not wireframe else [], "tris": tris, "tri_colors": tri_colors, "segs": segs,
            "faces": len(quads)}


def centroid_segments(model, visible, colors, leaf_color=None):
    """Tiny vertical segments at block (sub-block) centres: drawn as dots (Centroids render mode)."""
    g = model.grid
    eps = g.dz * 0.02
    out = []
    if model.sub:
        for i, leaf in model.sub.leaves():
            if visible[i]:
                x, y, z = model.sub.centre(g, i, leaf)
                out.append(((x, y, z - eps), (x, y, z + eps), (leaf_color(leaf[4]) if leaf_color else None)
                            or colors[i]))
        return out
    nxy = g.nx * g.ny
    for idx in range(g.total_blocks):
        if visible[idx]:
            iz, rest = divmod(idx, nxy)
            iy, ix = divmod(rest, g.nx)
            x, y, z = g.center(ix, iy, iz)
            out.append(((x, y, z - eps), (x, y, z + eps), colors[idx]))
    return out


def _hull(points):
    """Convex hull of 2D points (monotone chain)."""
    pts = sorted(set(points))
    if len(pts) < 3:
        return pts

    def half(seq):
        out = []
        for p in seq:
            while len(out) > 1 and ((out[-1][0] - out[-2][0]) * (p[1] - out[-2][1])
                                    - (out[-1][1] - out[-2][1]) * (p[0] - out[-2][0])) <= 0:
                out.pop()
            out.append(p)
        return out[:-1]

    return half(pts) + half(pts[::-1])


def section_block_rects(section, model, visible, colors, buffer, max_rects=60000, leaf_color=None):
    """Blocks (sub-blocks) whose centre lies within `buffer` of the section trace, for the 2D view:
    (u0, z0, u1, z1, rgb) rectangles (width = the larger horizontal size), or ([(u, z), ...], rgb) outlines of the
    projected block for a rotated grid."""
    g, sub = model.grid, model.sub
    rects = []
    xs = [p[0] for p in section.trace]
    ys = [p[1] for p in section.trace]
    reach = buffer + max(g.dx, g.dy) + (max(g.dz, g.dx) if g.rotated else 0.0)

    def near(x, y):
        return min(xs) - reach <= x <= max(xs) + reach and min(ys) - reach <= y <= max(ys) + reach

    def add(centre, low, size, rgb):
        if not near(centre[0], centre[1]):
            return
        u, dist = section.project(centre[0], centre[1])
        if dist > buffer:
            return
        if g.rotated:
            corners = [g.world(low[0] + size[0] * i, low[1] + size[1] * j, low[2] + size[2] * k)
                       for i in (0, 1) for j in (0, 1) for k in (0, 1)]
            outline = _hull([(u + section.project(p[0], p[1])[0] - u, p[2]) for p in corners])
            rects.append((outline, rgb))
        else:
            w = max(size[0], size[1])
            rects.append((u - w / 2, centre[2] - size[2] / 2, u + w / 2, centre[2] + size[2] / 2, rgb))

    if sub:
        for i, leaf in sub.leaves():
            if visible[i]:
                low, size = sub.box(g, i, leaf)
                add(sub.centre(g, i, leaf), low, size, (leaf_color(leaf[4]) if leaf_color else None) or colors[i])
                if len(rects) >= max_rects:
                    break
        return rects
    size = (g.dx, g.dy, g.dz)
    for idx in range(g.total_blocks):
        if visible[idx]:
            ix, iy, iz = g.ijk(idx)
            add(g.center(ix, iy, iz), ((ix - 0.5) * g.dx, (iy - 0.5) * g.dy, (iz - 0.5) * g.dz), size, colors[idx])
            if len(rects) >= max_rects:
                break
    return rects


SUMMARY_COLUMNS = ["Group", "Cut-off", "Blocks", "Volume (m3)", "Density (t/m3)", "Tonnage (t)", "Mean grade",
                   "Contained metal"]


MI_LABEL = classification.MEASURED + " + " + classification.INDICATED


def summary_columns(class_attr=None):
    return SUMMARY_COLUMNS[:1] + (["Class"] if class_attr else []) + SUMMARY_COLUMNS[1:]


def compute_resource_summary(model, grade_field=None, group_attr=None, cutoffs=None, class_attr=None,
                             criteria=None):
    """Aggregates active blocks. Rows follow summary_columns(class_attr).

    group_attr: 'lithology' / 'domain' / None (one 'All' group). cutoffs: list of grade cut-offs - one row per group
    and cut-off (grade >= cut-off); None = no cut-off. Mean grade is tonnage-weighted and contained metal is
    sum(tonnage x grade) in grade units x tonnes (e.g. g/t x t = g).

    Classification: criteria (classification.Criteria) classifies the blocks of grade_field first; class_attr uses an
    existing class column. Each group and cut-off then has the rows Measured, Indicated, Measured + Indicated,
    Inferred and, if any, Unclassified. Inferred is never added to the other classes."""
    if criteria is not None:
        if not grade_field:
            raise ValueError("Classification needs a grade attribute.")
        classification.classify(model, grade_field, criteria)
        class_attr = grade_field + classification.SUFFIX
    a = model.attributes
    n = model.grid.total_blocks
    vol = model.grid.block_volume
    grades = a.get(grade_field) if grade_field else None
    if grade_field and grades is None:
        raise ValueError("Unknown block attribute: %s" % grade_field)
    classes = a.get(class_attr) if class_attr else None
    if class_attr and classes is None:
        raise ValueError("Unknown block attribute: %s" % class_attr)
    groups = a.get(group_attr) if group_attr else None
    names = sorted({groups[i] or "(none)" for i in range(n) if a["active"][i]}) if groups else ["All"]
    cuts = list(cutoffs) if cutoffs else [None]
    parts_of = [block_parts(model, i, group_attr if groups else None, grade_field) if a["active"][i] else []
                for i in range(n)]
    if groups:
        names = sorted({g for parts in parts_of for g, _s, _v in parts}) or names
    rows = []
    for name in names:
        for cut in cuts:
            sums = {}                   # class -> [blocks, volume, tonnage, metal, tonnage with a grade]
            for i in range(n):
                counted = False
                for group, share, g in parts_of[i]:
                    if groups and group != name:
                        continue
                    if cut is not None and (g is None or g < cut):
                        continue
                    key = (classes[i] or classification.UNCLASSIFIED) if classes is not None else None
                    t = sums.setdefault(key, [0, 0.0, 0.0, 0.0, 0.0])
                    tonnage = a["tonnage"][i] * (share / a["volume_fraction"][i] if a["volume_fraction"][i] else 0.0)
                    t[0] += not counted
                    counted = True
                    t[1] += vol * share
                    t[2] += tonnage
                    if g is not None:
                        t[3] += tonnage * g
                        t[4] += tonnage
            if classes is None:
                parts = [(None, sums.get(None))]
            else:
                measured, indicated = (sums.get(c) for c in classification.CLASSES[:2])
                both = [x + y for x, y in zip(measured or [0] * 5, indicated or [0] * 5, strict=True)]
                parts = [(classification.MEASURED, measured), (classification.INDICATED, indicated),
                         (MI_LABEL, both), (classification.INFERRED, sums.get(classification.INFERRED))]
                if classification.UNCLASSIFIED in sums:
                    parts.append((classification.UNCLASSIFIED, sums[classification.UNCLASSIFIED]))
            for label, total in parts:
                cnt, volume, tonnage, metal, gt = total or (0, 0.0, 0.0, 0.0, 0.0)
                row = [name] + ([] if label is None else [label])
                rows.append(row + ["-" if cut is None else cut, cnt, volume, (tonnage / volume) if volume else 0.0,
                                   tonnage, (metal / gt) if gt else None, metal if grades is not None else None])
    return rows


def block_parts(model, i, group_attr=None, grade_field=None):
    """[(group, share of the block volume, grade)] of one block: one part without sub-blocking, otherwise one per
    group (and per unit with its own estimate) of the sub-blocks."""
    a = model.attributes
    grade = a[grade_field][i] if grade_field else None
    sub = model.sub
    if not sub:
        group = (a[group_attr][i] or "(none)") if group_attr else "All"
        return [(group, a["volume_fraction"][i], grade)]
    own = sub.part_grades.get(grade_field)
    unit_attr = own[0] if own else group_attr
    out = []
    for (group, unit), share in sorted(sub.shares(i, (group_attr, unit_attr)).items(), key=lambda kv: str(kv[0])):
        if group_attr and group_attr not in sub.attrs:
            group = a[group_attr][i]
        value = own[1].get((i, unit or ""), own[1].get((i, unit), grade)) if own else grade
        out.append(((group or "(none)") if group_attr else "All", share, value))
    return out


def export_report_csv(path, headers, rows, notes=()):
    """A resource report table as CSV (UTF-8); notes (e.g. the classification limits) follow after an empty line."""
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow([_csv_safe(h) for h in headers])
        for row in rows:
            w.writerow(["" if v is None else _csv_safe(v) for v in row])
        if notes:
            w.writerow([])
            for note in notes:
                w.writerow([_csv_safe(note)])
    return len(rows)


def _csv_safe(value):
    """Neutralises spreadsheet formula injection: text starting with = + - @ (or a control character) gets a
    leading apostrophe. Numbers are written unchanged."""
    if isinstance(value, str) and value != "-" and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def export_csv(model, path, active_only=True, attributes=None):
    """Writes blocks to CSV (UTF-8): IX, IY, IZ, X, Y, Z, DX, DY, DZ (+ AZIMUTH, DIP of a rotated grid) +
    attributes; with sub-blocks one row per sub-block. Returns the number of rows."""
    g = model.grid
    attrs = [k for k in (attributes if attributes is not None else model.attributes) if k in model.attributes]
    act = model.attributes["active"]
    turn = [g.azimuth, g.dip] if g.rotated else []
    written = 0
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["IX", "IY", "IZ", "X", "Y", "Z", "DX", "DY", "DZ"] + (["AZIMUTH", "DIP"] if turn else []) + attrs)
        if model.sub:
            rows = _sub_rows(model, attrs)
        else:
            rows = ((i, g.center(*g.ijk(i)), (g.dx, g.dy, g.dz), None) for i in range(g.total_blocks)
                    if act[i] or not active_only)
        for idx, centre, size, values in rows:
            if values is None:
                values = [model.attributes[k][idx] for k in attrs]
            w.writerow(list(g.ijk(idx)) + list(centre) + list(size) + turn
                       + ["" if v is None else _csv_safe(v) for v in values])
            written += 1
    return written


def _sub_rows(model, attrs):
    """(parent, centre, size, attribute values) of every sub-block."""
    g, sub, a = model.grid, model.sub, model.attributes
    for i, leaf in sub.leaves():
        _low, size = sub.box(g, i, leaf)
        labels = dict(zip(sub.attrs, leaf[4], strict=True))
        values = []
        for k in attrs:
            own = sub.part_grades.get(k)
            if k in labels:
                values.append(labels[k])
            elif k == "volume_fraction":
                values.append(1.0)
            elif k == "tonnage":
                values.append(size[0] * size[1] * size[2] * a["density"][i])
            elif own and (i, labels.get(own[0])) in own[1]:
                values.append(own[1][(i, labels.get(own[0]))])
            else:
                values.append(a[k][i])
        yield i, sub.centre(g, i, leaf), size, values


def sub_points(model, sub=1, only_active=True):
    """Sample points inside the blocks: sub x sub x sub points per block (1 = the centroid).
    Returns (points, owners) where owners[i] is the block index of points[i]."""
    g = model.grid
    if model.sub:                       # the sub-blocks are the sample points, in the order clip_blocks expects
        pts, owners = [], []
        for i, leaf in model.sub.leaves():
            pts.append(model.sub.centre(g, i, leaf))
            owners.append(i)
        return pts, owners
    sub = max(1, int(sub))
    act = model.attributes["active"]
    count = sum(1 for a in act if a) if only_active else g.total_blocks
    if count * sub ** 3 > MAX_SUB_POINTS:
        raise ValueError("Too many sample points (%s). Use a lower sub-sampling or a smaller grid."
                         % format(count * sub ** 3, ","))
    offs = [((k + 0.5) / sub - 0.5) for k in range(sub)]
    pts, owners = [], []
    for idx in range(g.total_blocks):
        if only_active and not act[idx]:
            continue
        ix, iy, iz = g.ijk(idx)
        for oz in offs:
            for oy in offs:
                for ox in offs:
                    pts.append(g.world((ix + ox) * g.dx, (iy + oy) * g.dy, (iz + oz) * g.dz))
                    owners.append(idx)
    return pts, owners


def assign_dominant(model, attr, labels, owners):
    """Sets model.attributes[attr][block] to the most frequent label of the block's sample points
    (ties go to the label seen first)."""
    n = model.grid.total_blocks
    col = model.attributes.setdefault(attr, [""] * n)
    votes = {}
    for lab, idx in zip(labels, owners, strict=False):
        d = votes.setdefault(idx, {})
        d[lab] = d.get(lab, 0) + 1
    for idx, d in votes.items():
        col[idx] = max(d.items(), key=lambda kv: kv[1])[0]
    return col


def assign_inside(model, attr, name, inside, owners, min_fraction=0.5):
    """Marks blocks whose share of sample points inside a closed mesh is >= min_fraction: attribute `attr`
    gets `name` and `<attr>_fraction` the inside share. Returns the number of marked blocks."""
    n = model.grid.total_blocks
    col = model.attributes.setdefault(attr, [""] * n)
    frac = model.attributes.setdefault(attr + "_fraction", [0.0] * n)
    hit, total = {}, {}
    for flag, idx in zip(inside, owners, strict=False):
        total[idx] = total.get(idx, 0) + 1
        if flag:
            hit[idx] = hit.get(idx, 0) + 1
    marked = 0
    for idx, t in total.items():
        f = hit.get(idx, 0) / t
        if f >= min_fraction and f > 0:
            col[idx] = name
            frac[idx] = f
            marked += 1
    return marked


def clip_blocks(model, selected, owners, keep_selected=True):
    """Limits the active blocks by a region (closed mesh, or the side of a surface).

    selected[i] says whether sample point i lies in the region; owners[i] is its block (see sub_points).
    keep_selected=True keeps what is inside the region (a vein, a lens), False removes it (an excavation).
    Blocks that are partly inside keep that share of their volume_fraction (more exact with sub-sampling).
    Returns (blocks removed, blocks kept); tonnage is recalculated."""
    a = model.attributes
    model.clipped = True
    if model.sub:
        return _clip_sub_blocks(model, selected, keep_selected)
    hit, total = {}, {}
    for flag, idx in zip(selected, owners, strict=False):
        total[idx] = total.get(idx, 0) + 1
        if flag:
            hit[idx] = hit.get(idx, 0) + 1
    removed = kept = 0
    for idx, t in total.items():
        share = min(1.0, max(0.0, hit.get(idx, 0) / t))
        keep = share if keep_selected else 1.0 - share
        if keep <= 1e-12:
            a["active"][idx] = False
            a["volume_fraction"][idx] = 0.0
            removed += 1
        else:
            a["volume_fraction"][idx] *= keep
            kept += 1
    update_tonnage(model)
    return removed, kept


def _clip_sub_blocks(model, selected, keep_selected):
    """selected: one flag per sub-block in the order of sub_points. Returns (blocks removed, blocks kept)."""
    sub = model.sub
    a = model.attributes
    flags = iter(selected)
    cells = {}
    for i, leaf in sub.leaves():
        if bool(next(flags)) == keep_selected:
            cells.setdefault(i, []).append(leaf)
    removed = 0
    for i in sub.cells:
        if i not in cells:
            removed += 1
    sub.cells = cells
    sub.part_grades = {}
    for i in range(model.grid.total_blocks):
        a["volume_fraction"][i] = sub.fraction(i)
        a["active"][i] = i in cells
    update_tonnage(model)
    return removed, len(cells)


def parse_cutoffs(text, max_n=50):
    """'0, 0.5; 1' -> [0.0, 0.5, 1.0] (commas or semicolons); an empty text gives None (= no cut-off)."""
    text = (text or "").strip()
    if not text:
        return None
    try:
        cuts = [float(x) for x in text.replace(";", ",").split(",") if x.strip()]
    except ValueError as exc:
        raise ValueError("Cut-offs must be comma-separated numbers.") from exc
    if not all(math.isfinite(c) for c in cuts):
        raise ValueError("Cut-offs must be finite numbers.")
    if len(cuts) > max_n:
        raise ValueError("Use at most %d cut-offs." % max_n)
    return cuts or None


COMPARE_COLUMNS = ["Attribute"] + SUMMARY_COLUMNS


def compare_grades(model, fields, group_attr=None, cutoffs=None):
    """Resource summary of several grade attributes side by side (different elements, or the same element
    estimated by different methods). Rows follow COMPARE_COLUMNS: [attribute] + summary row."""
    if not fields:
        raise ValueError("Choose at least one grade attribute.")
    rows = []
    for f in fields:
        for row in compute_resource_summary(model, f, group_attr, cutoffs):
            rows.append([f] + row)
    return rows


def grade_tonnage_curve(model, field, steps=30, group_attr=None, group=None):
    """Grade-tonnage curve of one grade attribute: [(cut-off, tonnage, mean grade, contained metal)] for `steps` + 1
    cut-offs spread evenly between the lowest and the highest block grade (blocks with grade >= cut-off).

    group_attr / group restrict the curve to one lithology or domain. Mean grade is tonnage weighted."""
    a = model.attributes
    grades = a.get(field)
    if grades is None:
        raise ValueError("Unknown block attribute: %s" % field)
    if steps < 2 or steps > 500:
        raise ValueError("The number of steps must be between 2 and 500.")
    groups = a.get(group_attr) if group_attr else None
    pairs = sorted((g, a["tonnage"][i] * share / a["volume_fraction"][i])
                   for i in range(model.grid.total_blocks) if a["active"][i] and a["tonnage"][i] > 0
                   for name, share, g in block_parts(model, i, group_attr if groups else None, field)
                   if g is not None and share > 0 and (groups is None or name == group))
    if not pairs:
        raise ValueError("No estimated blocks with a tonnage - estimate the grade and check the density first.")
    lo, hi = pairs[0][0], pairs[-1][0]
    tons = [0.0] * (len(pairs) + 1)          # suffix sums: tons[i] = tonnage of pairs[i:]
    metal = [0.0] * (len(pairs) + 1)
    for i in range(len(pairs) - 1, -1, -1):
        tons[i] = tons[i + 1] + pairs[i][1]
        metal[i] = metal[i + 1] + pairs[i][1] * pairs[i][0]
    out = []
    keys = [g for g, _ in pairs]
    for k in range(steps + 1):
        cut = lo + (hi - lo) * k / steps
        i = bisect.bisect_left(keys, cut - 1e-12 * max(1.0, abs(cut)))
        out.append((cut, tons[i], (metal[i] / tons[i]) if tons[i] > 0 else None, metal[i]))
    return out
