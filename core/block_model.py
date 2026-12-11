"""Block model: grid definition, column-oriented storage, topography clipping, display geometry,
resource summary and CSV export. Pure Python (no NumPy needed)."""
import bisect
import csv
import math
from dataclasses import dataclass, field

MAX_BLOCKS = 2_000_000
MAX_SUB_POINTS = 5_000_000      # cap on sample points (blocks x sub^3) so sub-sampling cannot exhaust memory


@dataclass(frozen=True)
class BlockGridSpec:
    """Axis-aligned block grid. (origin_x, origin_y, origin_z) is the CENTRE of block (0, 0, 0)."""

    origin_x: float
    origin_y: float
    origin_z: float
    dx: float
    dy: float
    dz: float
    nx: int
    ny: int
    nz: int
    azimuth: float = 0.0          # reserved for a future horizontal rotation (degrees); must be 0 for now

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
        if self.azimuth != 0.0:
            raise ValueError("Grid rotation is not supported yet (azimuth must be 0).")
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
        return (self.origin_x + ix * self.dx, self.origin_y + iy * self.dy, self.origin_z + iz * self.dz)

    def bounds(self):
        """(xmin, xmax, ymin, ymax, zmin, zmax) of the outer faces of the grid."""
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


def fit_grid_to_bounds(bounds, dx, dy, dz, padding_blocks=0.5, max_blocks=MAX_BLOCKS):
    """Grid covering bounds (xmin, xmax, ymin, ymax, zmin, zmax) plus padding_blocks * block size on every side."""
    xmin, xmax, ymin, ymax, zmin, zmax = bounds
    if not all(math.isfinite(v) for v in bounds):
        raise ValueError("The extent contains non-finite values.")
    if dx <= 0 or dy <= 0 or dz <= 0:
        raise ValueError("Block dimensions (dX, dY, dZ) must be positive.")
    x0, x1 = xmin - padding_blocks * dx, xmax + padding_blocks * dx
    y0, y1 = ymin - padding_blocks * dy, ymax + padding_blocks * dy
    z0, z1 = zmin - padding_blocks * dz, zmax + padding_blocks * dz
    nx = max(1, int(math.ceil((x1 - x0) / dx - 1e-9)))
    ny = max(1, int(math.ceil((y1 - y0) / dy - 1e-9)))
    nz = max(1, int(math.ceil((z1 - z0) / dz - 1e-9)))
    grid = BlockGridSpec(x0 + dx / 2, y0 + dy / 2, z0 + dz / 2, dx, dy, dz, nx, ny, nz)
    grid.validate(max_blocks)
    return grid


def apply_topography_mask(model, height_fn):
    """Marks blocks whose centre is above the topography as inactive (air blocks) and stores in
    volume_fraction the share of every remaining block that lies below the topography (exact for a
    per-column height, so top benches get a correct tonnage). height_fn(x, y) -> elevation."""
    g = model.grid
    active = model.attributes["active"]
    frac = model.attributes["volume_fraction"]
    for iy in range(g.ny):
        y = g.origin_y + iy * g.dy
        for ix in range(g.nx):
            zt = height_fn(g.origin_x + ix * g.dx, y)
            for iz in range(g.nz):
                zc = g.origin_z + iz * g.dz
                idx = iz * (g.nx * g.ny) + iy * g.nx + ix
                below = min(1.0, max(0.0, (zt - (zc - g.dz / 2)) / g.dz))
                if zc <= zt:
                    active[idx] = True
                    frac[idx] = below
                else:
                    active[idx] = False
                    frac[idx] = 0.0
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


def build_display_mesh(model, visible, colors, wireframe=False):
    """Outer-shell geometry: a face is emitted only when its neighbour is outside the grid, hidden or
    filtered out, so interior faces between visible blocks are never drawn.

    Returns dict(verts, tris, tri_colors, segs, faces). For wireframe=True, tris is empty and segs holds
    the (deduplicated) edges of the outer faces."""
    g = model.grid
    nx, ny, nz = g.nx, g.ny, g.nz
    nxy = nx * ny
    x0, y0, z0 = g.origin_x - g.dx / 2, g.origin_y - g.dy / 2, g.origin_z - g.dz / 2
    verts, vmap = [], {}

    def corner(i, j, k):
        key = (k * (ny + 1) + j) * (nx + 1) + i
        v = vmap.get(key)
        if v is None:
            v = len(verts)
            verts.append((x0 + i * g.dx, y0 + j * g.dy, z0 + k * g.dz))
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


def centroid_segments(model, visible, colors):
    """Tiny vertical segments at block centres: drawn as dots (Centroids render mode)."""
    g = model.grid
    eps = g.dz * 0.02
    out = []
    nxy = g.nx * g.ny
    for idx in range(g.total_blocks):
        if visible[idx]:
            iz, rest = divmod(idx, nxy)
            iy, ix = divmod(rest, g.nx)
            x, y, z = g.center(ix, iy, iz)
            out.append(((x, y, z - eps), (x, y, z + eps), colors[idx]))
    return out


def section_block_rects(section, model, visible, colors, buffer, max_rects=60000):
    """Blocks whose centre lies within `buffer` of the section trace, as (u0, z0, u1, z1, rgb) rectangles
    for the 2D view (width = the larger horizontal block size)."""
    g = model.grid
    xs = [p[0] for p in section.trace]
    ys = [p[1] for p in section.trace]
    pad = buffer + max(g.dx, g.dy)
    ix0 = max(0, int((min(xs) - pad - g.origin_x) / g.dx))
    ix1 = min(g.nx - 1, int((max(xs) + pad - g.origin_x) / g.dx) + 1)
    iy0 = max(0, int((min(ys) - pad - g.origin_y) / g.dy))
    iy1 = min(g.ny - 1, int((max(ys) + pad - g.origin_y) / g.dy) + 1)
    w = max(g.dx, g.dy)
    rects = []
    nxy = g.nx * g.ny
    for iy in range(iy0, iy1 + 1):
        y = g.origin_y + iy * g.dy
        for ix in range(ix0, ix1 + 1):
            u, dist = section.project(g.origin_x + ix * g.dx, y)
            if dist > buffer:
                continue
            for iz in range(g.nz):
                idx = iz * nxy + iy * g.nx + ix
                if visible[idx]:
                    zc = g.origin_z + iz * g.dz
                    rects.append((u - w / 2, zc - g.dz / 2, u + w / 2, zc + g.dz / 2, colors[idx]))
                    if len(rects) >= max_rects:
                        return rects
    return rects


SUMMARY_COLUMNS = ["Group", "Cut-off", "Blocks", "Volume (m3)", "Density (t/m3)", "Tonnage (t)", "Mean grade",
                   "Contained metal"]


def compute_resource_summary(model, grade_field=None, group_attr=None, cutoffs=None):
    """Aggregates active blocks. Rows follow SUMMARY_COLUMNS.

    group_attr: 'lithology' / 'domain' / None (one 'All' group). cutoffs: list of grade cut-offs - one row per group
    and cut-off (grade >= cut-off); None = no cut-off. Mean grade is tonnage-weighted and contained metal is
    sum(tonnage x grade) in grade units x tonnes (e.g. g/t x t = g)."""
    a = model.attributes
    n = model.grid.total_blocks
    vol = model.grid.block_volume
    grades = a.get(grade_field) if grade_field else None
    if grade_field and grades is None:
        raise ValueError("Unknown block attribute: %s" % grade_field)
    groups = a.get(group_attr) if group_attr else None
    names = sorted({groups[i] or "(none)" for i in range(n) if a["active"][i]}) if groups else ["All"]
    cuts = list(cutoffs) if cutoffs else [None]
    rows = []
    for name in names:
        for cut in cuts:
            cnt, volume, tonnage, metal, gt = 0, 0.0, 0.0, 0.0, 0.0
            for i in range(n):
                if not a["active"][i]:
                    continue
                if groups and (groups[i] or "(none)") != name:
                    continue
                g = grades[i] if grades is not None else None
                if cut is not None and (g is None or g < cut):
                    continue
                cnt += 1
                volume += vol * a["volume_fraction"][i]
                tonnage += a["tonnage"][i]
                if g is not None:
                    metal += a["tonnage"][i] * g
                    gt += a["tonnage"][i]
            rows.append([name, "-" if cut is None else cut, cnt, volume, (tonnage / volume) if volume else 0.0,
                         tonnage, (metal / gt) if gt else None, metal if grades is not None else None])
    return rows


def _csv_safe(value):
    """Neutralises spreadsheet formula injection: text starting with = + - @ (or a control character) gets a
    leading apostrophe. Numbers are written unchanged."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def export_csv(model, path, active_only=True, attributes=None):
    """Writes blocks to CSV (UTF-8): IX, IY, IZ, X, Y, Z, DX, DY, DZ + attributes. Returns the number of rows."""
    g = model.grid
    attrs = [k for k in (attributes if attributes is not None else model.attributes) if k in model.attributes]
    act = model.attributes["active"]
    written = 0
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["IX", "IY", "IZ", "X", "Y", "Z", "DX", "DY", "DZ"] + attrs)
        for idx in range(g.total_blocks):
            if active_only and not act[idx]:
                continue
            ix, iy, iz = g.ijk(idx)
            x, y, z = g.center(ix, iy, iz)
            row = [ix, iy, iz, x, y, z, g.dx, g.dy, g.dz]
            for k in attrs:
                v = model.attributes[k][idx]
                row.append("" if v is None else _csv_safe(v))
            w.writerow(row)
            written += 1
    return written


def sub_points(model, sub=1, only_active=True):
    """Sample points inside the blocks: sub x sub x sub points per block (1 = the centroid).
    Returns (points, owners) where owners[i] is the block index of points[i]."""
    g = model.grid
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
        cx, cy, cz = g.center(ix, iy, iz)
        for oz in offs:
            for oy in offs:
                for ox in offs:
                    pts.append((cx + ox * g.dx, cy + oy * g.dy, cz + oz * g.dz))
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
    pairs = sorted((grades[i], a["tonnage"][i]) for i in range(model.grid.total_blocks)
                   if a["active"][i] and grades[i] is not None and a["tonnage"][i] > 0
                   and (groups is None or (groups[i] or "(none)") == group))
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
