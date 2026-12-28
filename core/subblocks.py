"""Octree sub-blocking of a block model along geological boundaries. Pure Python.

The parent blocks stay as they are (estimation and classification work on them). Every block with material has a list of
leaves (x, y, z, size, labels) in units of the finest sub-block; a leaf is split into 8 where 27 probe points of it
carry different labels (unit, domain, tectonic block, above the topography), down to the chosen level, and equal
siblings are merged again. A boundary that misses every probe point of a block (thinner than half a block) is not
found. Resources are summed over the leaves; grades come from the parent block (part_grades: separate grades for the
other units of a block when the estimate was restricted by domain)."""
from .util import Cancelled

MAX_LEVEL = 3                   # 8 sub-blocks per axis
MAX_LEAVES = 1_500_000
CHUNK = 20000
AIR = "\0air"                   # probe label above the topography; leaves with it are dropped


class SubBlocks:
    def __init__(self, level):
        self.level = level
        self.size = 1 << level          # finest sub-blocks per parent axis
        self.attrs = []                 # names of the labels of a leaf
        self.cells = {}                 # parent index -> [(x, y, z, size, labels)]
        self.part_grades = {}           # grade field -> (label attribute, {(parent, label): grade or None})

    @property
    def count(self):
        return sum(len(leaves) for leaves in self.cells.values())

    def leaves(self):
        """(parent, leaf) in a fixed order."""
        for i in sorted(self.cells):
            for leaf in self.cells[i]:
                yield i, leaf

    def fraction(self, i):
        """Share of the parent block that the leaves fill."""
        return sum(leaf[3] ** 3 for leaf in self.cells.get(i, ())) / float(self.size ** 3)

    def shares(self, i, names):
        """{(value of names[0], value of names[1], ...): share of the parent volume}; None for a name not labelled."""
        where = [self.attrs.index(n) if n in self.attrs else None for n in names]
        out = {}
        for leaf in self.cells.get(i, ()):
            key = tuple(None if w is None else leaf[4][w] for w in where)
            out[key] = out.get(key, 0.0) + leaf[3] ** 3 / float(self.size ** 3)
        return out

    def box(self, grid, i, leaf):
        """((u0, v0, w0), (du, dv, dw)) of a leaf in the local axes of the grid, from the origin."""
        ix, iy, iz = grid.ijk(i)
        x, y, z, s, _labels = leaf
        low = tuple((index - 0.5 + offset / self.size) * d for index, offset, d in
                    zip((ix, iy, iz), (x, y, z), (grid.dx, grid.dy, grid.dz), strict=True))
        return low, (grid.dx * s / self.size, grid.dy * s / self.size, grid.dz * s / self.size)

    def centre(self, grid, i, leaf):
        low, size = self.box(grid, i, leaf)
        return grid.world(*(a + b / 2.0 for a, b in zip(low, size, strict=True)))


def _below_possible(grid, i, height_fn):
    corners = grid.corners(*grid.ijk(i))
    return min(p[2] for p in corners) < max(height_fn(p[0], p[1]) for p in corners)


def refine(model, names, label_fn, level, height_fn=None, progress=None, cancelled=None):
    """Splits the blocks where the labels change and stores them in model.sub; updates the parent blocks.

    names: attributes being assigned; label_fn(points) -> one tuple of their values per point (None = keep the value
    the leaf already has). Attributes assigned earlier are inherited by the new leaves. height_fn: topography (material above it is removed). Parent blocks
    without any material become inactive."""
    grid = model.grid
    old = model.sub
    if not 0 <= level <= MAX_LEVEL:
        raise ValueError("The sub-block level must be 0 to %d." % MAX_LEVEL)
    sub = SubBlocks(max(level, old.level if old else 0))
    F = sub.size
    a = model.attributes
    old_names = old.attrs if old else []
    sub.attrs = old_names + [n for n in names if n not in old_names]
    queue = []
    if old:
        scale = F // old.size
        for i, leaf in old.leaves():
            x, y, z, s, labels = leaf
            queue.append((i, x * scale, y * scale, z * scale, s * scale, dict(zip(old_names, labels, strict=True))))
    else:
        for i in range(grid.total_blocks):
            if a["active"][i] or (height_fn and not model.clipped and _below_possible(grid, i, height_fn)):
                queue.append((i, 0, 0, 0, F, {}))
    if len(queue) > MAX_LEAVES:
        raise ValueError("Too many sub-blocks - use larger blocks or a lower sub-block level.")
    cache = {}                                  # half-units of the finest sub-block, shared by neighbouring cells

    def keys(i, x, y, z, s):
        ix, iy, iz = grid.ijk(i)
        bx, by, bz = 2 * (ix * F + x), 2 * (iy * F + y), 2 * (iz * F + z)
        centre = (bx + s, by + s, bz + s)
        return centre, [(bx + p, by + q, bz + r) for p in (0, s, 2 * s) for q in (0, s, 2 * s) for r in (0, s, 2 * s)]

    def evaluate(wanted):
        wanted = [k for k in wanted if k not in cache]
        for start in range(0, len(wanted), CHUNK):
            if cancelled and cancelled():
                raise Cancelled()
            part = wanted[start:start + CHUNK]
            points = [grid.world((k[0] / (2.0 * F) - 0.5) * grid.dx, (k[1] / (2.0 * F) - 0.5) * grid.dy,
                                 (k[2] / (2.0 * F) - 0.5) * grid.dz) for k in part]
            below = [height_fn is None or p[2] <= height_fn(p[0], p[1]) for p in points]
            labels = iter(label_fn([p for p, ok in zip(points, below, strict=True) if ok]))
            for k, ok in zip(part, below, strict=True):
                cache[k] = tuple(next(labels)) if ok else AIR

    finest = F >> level                             # leaves of this size are not split further
    done = {}
    total = max(1, len(queue))
    step = 0
    while queue:
        probes, wanted = [], set()
        for cell in queue:
            centre, lattice = keys(*cell[:5])
            split_possible = cell[4] > finest
            probes.append((centre, lattice if split_possible else None))
            wanted.update(lattice if split_possible else (centre,))
        evaluate(wanted)
        nxt = []
        for (i, x, y, z, s, inherited), (centre, lattice) in zip(queue, probes, strict=True):
            if lattice and len({cache[k] for k in lattice}) > 1:
                h = s // 2
                nxt.extend((i, x + p, y + q, z + r, h, inherited) for p in (0, h) for q in (0, h) for r in (0, h))
                continue
            label = cache[centre]
            if label == AIR:
                continue
            values = dict(inherited)
            values.update((n, v) for n, v in zip(names, label, strict=True) if v is not None)
            done.setdefault(i, []).append((x, y, z, s, tuple(values.get(n, "") for n in sub.attrs)))
        queue = nxt
        if len(queue) + sum(len(v) for v in done.values()) > MAX_LEAVES:
            raise ValueError("Too many sub-blocks - use larger blocks or a lower sub-block level.")
        step += 1
        if progress:
            progress(min(1.0, step / (level + 1.0)) if total else 1.0)
    for i, leaves in done.items():
        sub.cells[i] = _merge(leaves, F)
    apply(model, sub)
    return sub


def _merge(leaves, F):
    """Joins 8 sibling leaves with the same labels, from the smallest size up."""
    size = 1
    while size < F:
        groups, rest = {}, []
        for leaf in leaves:
            if leaf[3] == size:
                parent = tuple(c - c % (2 * size) for c in leaf[:3])
                groups.setdefault(parent, []).append(leaf)
            else:
                rest.append(leaf)
        for parent, group in groups.items():
            if len(group) == 8 and len({leaf[4] for leaf in group}) == 1:
                rest.append(parent + (2 * size, group[0][4]))
            else:
                rest.extend(group)
        leaves, size = rest, 2 * size
    return sorted(leaves)


def apply(model, sub):
    """Stores sub in the model: volume_fraction, active and the dominant labels of the parents."""
    a = model.attributes
    n = model.grid.total_blocks
    model.sub = sub
    sub.part_grades = {}
    fractions = [sub.fraction(i) for i in range(n)]
    a["volume_fraction"] = fractions
    a["active"] = [f > 0 for f in fractions]
    volume = model.grid.block_volume
    a["tonnage"] = [volume * f * d for f, d in zip(fractions, a["density"], strict=True)]
    for name in sub.attrs:
        column = [""] * n
        for i in sub.cells:
            shares = sub.shares(i, (name,))
            column[i] = max(sorted(shares, key=lambda k: str(k[0])), key=shares.get)[0] or ""
        a[name] = column


def remove_attribute(model, name):
    sub = model.sub
    if sub and name in sub.attrs:
        k = sub.attrs.index(name)
        sub.attrs.pop(k)
        sub.cells = {i: [leaf[:4] + (leaf[4][:k] + leaf[4][k + 1:],) for leaf in leaves]
                     for i, leaves in sub.cells.items()}


def estimate_other_units(model, field, attr, estimate):
    """Separate parent grades for the units that are not dominant in their block (estimation restricted by domain).

    estimate(shim) runs the same estimation on a model whose attribute attr holds one unit; the shim has the attributes
    of a block model."""
    sub = model.sub
    others = {}                                 # unit -> [parents]
    for i in sub.cells:
        for (label,) in sub.shares(i, (attr,)):
            if label != model.attributes[attr][i]:
                others.setdefault(label, []).append(i)
    values = {}
    n = model.grid.total_blocks
    for label, parents in sorted(others.items(), key=lambda kv: str(kv[0])):
        shim = type(model)(model.name, model.grid)
        active = [False] * n
        for i in parents:
            active[i] = True
        shim.attributes = {"active": active, attr: [label or ""] * n}
        if label:
            estimate(shim)
        column = shim.attributes.get(field)
        values.update({(i, label): column[i] if column else None for i in parents})
    sub.part_grades[field] = (attr, values)
    return len(values)
