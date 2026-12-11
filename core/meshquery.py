"""Point-in-mesh test for closed triangle meshes (ray casting along +X with a Y/Z bucket index) and the height of
an open surface mesh above a point."""
import math

from .util import Cancelled


def points_in_mesh(points, verts, tris, progress=None, cancelled=None):
    """Returns [bool] - True when the point lies inside the (closed) mesh.

    A ray is cast from each point along +X; an odd number of crossings means inside. The mesh should be closed
    (grade shells, lithology bodies and model bodies are; an open DXF wireframe gives unreliable results).
    Triangles are indexed in a Y/Z bucket grid so each point only tests a few triangles."""
    if not tris or not points:
        return [False] * len(points)
    ys = [v[1] for v in verts]
    zs = [v[2] for v in verts]
    xs = [v[0] for v in verts]
    x0, x1, y0, y1, z0, z1 = min(xs), max(xs), min(ys), max(ys), min(zs), max(zs)
    size = max(x1 - x0, y1 - y0, z1 - z0, 1e-9)
    ox, oy = 1.2345e-7 * size, 2.3456e-7 * size          # tiny offset: rays never hit edges/vertices exactly
    g = max(4, min(128, int(math.sqrt(len(tris)) / 2)))
    cw = max((y1 - y0) / g, 1e-12)
    ch = max((z1 - z0) / g, 1e-12)
    cells = {}
    tri_data = []
    for a, b, c in tris:
        pa, pb, pc = verts[a], verts[b], verts[c]
        ux, uy, uz = pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2]
        wx, wy, wz = pc[0] - pa[0], pc[1] - pa[1], pc[2] - pa[2]
        nx, ny, nz = uy * wz - uz * wy, uz * wx - ux * wz, ux * wy - uy * wx
        if abs(nx) < 1e-14 * size * size:
            continue                                    # parallel to the ray (edge-on in Y/Z): never crossed
        k = len(tri_data)
        tri_data.append((pa[0], pa[1], pa[2], nx, ny, nz, pa[1], pa[2], pb[1], pb[2], pc[1], pc[2]))
        ty0, ty1 = min(pa[1], pb[1], pc[1]), max(pa[1], pb[1], pc[1])
        tz0, tz1 = min(pa[2], pb[2], pc[2]), max(pa[2], pb[2], pc[2])
        for i in range(int((ty0 - y0) / cw), int((ty1 - y0) / cw) + 1):
            for j in range(int((tz0 - z0) / ch), int((tz1 - z0) / ch) + 1):
                cells.setdefault((min(i, g), min(j, g)), []).append(k)
    out = []
    n = len(points)
    for q, (px, py, pz) in enumerate(points):
        if cancelled and q % 256 == 0 and cancelled():
            raise Cancelled()
        if progress and q % 2048 == 0:
            progress(q / n)
        if px > x1 or py < y0 or py > y1 or pz < z0 or pz > z1:
            out.append(False)
            continue
        y, z = py + ox, pz + oy
        cnt = 0
        for k in cells.get((min(int((y - y0) / cw), g), min(int((z - z0) / ch), g)), ()):
            ax, ay, az, nx, ny, nz, ay_, az_, by, bz, cy, cz = tri_data[k]
            # 2D barycentric test in the Y/Z plane
            d = (by - ay_) * (cz - az_) - (bz - az_) * (cy - ay_)
            if d == 0:
                continue
            u = ((y - ay_) * (cz - az_) - (z - az_) * (cy - ay_)) / d
            v = ((by - ay_) * (z - az_) - (bz - az_) * (y - ay_)) / d
            if u < 0 or v < 0 or u + v > 1:
                continue
            xh = ax - (ny * (y - ay) + nz * (z - az)) / nx      # x of the plane at (y, z)
            if xh > px:
                cnt += 1
        out.append(cnt % 2 == 1)
    if progress:
        progress(1.0)
    return out


def surface_heights(points, verts, tris, progress=None, cancelled=None):
    """Elevation of a (possibly open) surface mesh above each point's X/Y: [float or None] (None = outside the
    mesh footprint). Where several triangles overlap in plan the highest one is used.

    Used to limit blocks or models by a surface (e.g. a pit shell, a weathering base, a hanging wall)."""
    if not tris or not points:
        return [None] * len(points)
    xs = [v[0] for v in verts]
    ys = [v[1] for v in verts]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    g = max(4, min(256, int(math.sqrt(len(tris)))))
    cw = max((x1 - x0) / g, 1e-12)
    ch = max((y1 - y0) / g, 1e-12)
    cells = {}
    data = []
    for a, b, c in tris:
        pa, pb, pc = verts[a], verts[b], verts[c]
        d = (pb[0] - pa[0]) * (pc[1] - pa[1]) - (pb[1] - pa[1]) * (pc[0] - pa[0])
        scale = math.hypot(pb[0] - pa[0], pb[1] - pa[1]) * math.hypot(pc[0] - pa[0], pc[1] - pa[1])
        if abs(d) <= 1e-12 * scale or scale == 0.0:
            continue            # vertical (or collapsed) triangle: no height at a point; relative, so it holds in UTM
        k = len(data)
        data.append((pa, pb, pc, d))
        for i in range(int((min(pa[0], pb[0], pc[0]) - x0) / cw), int((max(pa[0], pb[0], pc[0]) - x0) / cw) + 1):
            for j in range(int((min(pa[1], pb[1], pc[1]) - y0) / ch), int((max(pa[1], pb[1], pc[1]) - y0) / ch) + 1):
                cells.setdefault((min(i, g), min(j, g)), []).append(k)
    out = []
    n = len(points)
    eps = 1e-9
    for q, (px, py, _pz) in enumerate(points):
        if cancelled and q % 256 == 0 and cancelled():
            raise Cancelled()
        if progress and q % 2048 == 0:
            progress(q / n)
        best = None
        if x0 <= px <= x1 and y0 <= py <= y1:
            for k in cells.get((min(int((px - x0) / cw), g), min(int((py - y0) / ch), g)), ()):
                pa, pb, pc, d = data[k]
                u = ((px - pa[0]) * (pc[1] - pa[1]) - (py - pa[1]) * (pc[0] - pa[0])) / d
                v = ((pb[0] - pa[0]) * (py - pa[1]) - (pb[1] - pa[1]) * (px - pa[0])) / d
                if u < -eps or v < -eps or u + v > 1 + eps:
                    continue
                z = pa[2] + u * (pb[2] - pa[2]) + v * (pc[2] - pa[2])
                if best is None or z > best:
                    best = z
        out.append(best)
    if progress:
        progress(1.0)
    return out


# ================================================================ topology: welding, orientation, quality report
def _bbox_size(verts):
    if not verts:
        return 1.0
    xs, ys, zs = zip(*verts, strict=False)
    return max(max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs), 1e-12)


def weld_vertices(verts, tris, tol=None):
    """Merges vertices closer than `tol` (default 1e-7 of the mesh size) and renumbers the triangles.

    Returns (verts, tris, merged) with the unreferenced vertices removed; triangles are kept one to one (also the
    ones that collapse to a line - see analyze_mesh for those)."""
    if tol is None:
        tol = 1e-7 * _bbox_size(verts)
    key_index, new_verts, remap = {}, [], {}
    for i, p in enumerate(verts):
        if not (math.isfinite(p[0]) and math.isfinite(p[1]) and math.isfinite(p[2])):
            remap[i] = None
            continue
        key = (round(p[0] / tol), round(p[1] / tol), round(p[2] / tol))
        j = key_index.get(key)
        if j is None:
            j = len(new_verts)
            key_index[key] = j
            new_verts.append(tuple(p))
        remap[i] = j
    new_tris = []
    for a, b, c in tris:
        ra, rb, rc = remap.get(a), remap.get(b), remap.get(c)
        if ra is None or rb is None or rc is None:
            new_tris.append((-1, -1, -1))                    # a triangle with a non-finite vertex: marked invalid
        else:
            new_tris.append((ra, rb, rc))
    used = sorted({i for t in new_tris for i in t if i >= 0})
    if len(used) != len(new_verts):
        compact = {old: new for new, old in enumerate(used)}
        new_verts = [new_verts[i] for i in used]
        new_tris = [(compact[a], compact[b], compact[c]) if a >= 0 else (-1, -1, -1) for a, b, c in new_tris]
    merged = len(verts) - len(new_verts)
    return new_verts, new_tris, merged


def signed_volume(verts, tris):
    """Signed volume enclosed by the triangles (positive when the normals point outwards, for a closed mesh)."""
    total = 0.0
    for a, b, c in tris:
        if a < 0:
            continue
        ax, ay, az = verts[a]
        bx, by, bz = verts[b]
        cx, cy, cz = verts[c]
        total += ax * (by * cz - bz * cy) - ay * (bx * cz - bz * cx) + az * (bx * cy - by * cx)
    return total / 6.0


def triangle_area2(verts, tri):
    """Twice the area of a triangle."""
    a, b, c = (verts[i] for i in tri)
    ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    wx, wy, wz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
    nx, ny, nz = uy * wz - uz * wy, uz * wx - ux * wz, ux * wy - uy * wx
    return math.sqrt(nx * nx + ny * ny + nz * nz)


def orient_consistently(tris):
    """Flips triangles so that neighbouring triangles traverse their shared edge in opposite directions.

    Works per connected piece (propagating from its first triangle) over edges shared by exactly two triangles.
    Returns (tris, flipped count). The outward direction is not decided here - see modelling.repair_mesh."""
    edges = {}
    for t, (a, b, c) in enumerate(tris):
        if a < 0:
            continue
        for u, v in ((a, b), (b, c), (c, a)):
            edges.setdefault((u, v) if u < v else (v, u), []).append((t, 1 if u < v else -1))
    neighbours = {}
    for users in edges.values():
        if len(users) == 2:
            (t1, d1), (t2, d2) = users
            neighbours.setdefault(t1, []).append((t2, d1, d2))
            neighbours.setdefault(t2, []).append((t1, d2, d1))
    flip = [None] * len(tris)
    for start in range(len(tris)):
        if flip[start] is not None or tris[start][0] < 0:
            continue
        flip[start] = False
        stack = [start]
        while stack:
            cur = stack.pop()
            for other, dcur, dother in neighbours.get(cur, ()):
                if flip[other] is not None:
                    continue
                effective = -dcur if flip[cur] else dcur
                flip[other] = dother != -effective
                stack.append(other)
    out = [(a, c, b) if flip[i] else (a, b, c) for i, (a, b, c) in enumerate(tris)]
    return out, sum(1 for f in flip if f)


def vertex_normals(verts, tris):
    """Area weighted unit vertex normals [(nx, ny, nz)] (smooth shading); (0, 0, 1) for unused vertices."""
    acc = [[0.0, 0.0, 0.0] for _ in verts]
    for a, b, c in tris:
        if a < 0:
            continue
        pa, pb, pc = verts[a], verts[b], verts[c]
        ux, uy, uz = pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2]
        wx, wy, wz = pc[0] - pa[0], pc[1] - pa[1], pc[2] - pa[2]
        n = (uy * wz - uz * wy, uz * wx - ux * wz, ux * wy - uy * wx)       # length = 2 x area = the weight
        for i in (a, b, c):
            s = acc[i]
            s[0] += n[0]
            s[1] += n[1]
            s[2] += n[2]
    out = []
    for s in acc:
        ln = math.sqrt(s[0] * s[0] + s[1] * s[1] + s[2] * s[2])
        out.append((s[0] / ln, s[1] / ln, s[2] / ln) if ln > 0 else (0.0, 0.0, 1.0))
    return out


def turn_inside_out_pieces(verts, tris):
    """Flips every closed, consistently oriented piece whose signed volume is negative (normals pointing inwards)."""
    parent = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b, c in tris:
        parent[find(a)] = find(b)
        parent[find(b)] = find(c)
    pieces = {}
    for i, (a, _b, _c) in enumerate(tris):
        pieces.setdefault(find(a), []).append(i)
    out, turned = list(tris), 0
    for members in pieces.values():
        part = [tris[i] for i in members]
        edge_use = {}
        for a, b, c in part:
            for u, w in ((a, b), (b, c), (c, a)):
                edge_use[(u, w)] = edge_use.get((u, w), 0) + 1
        closed = all(n == 1 and (w, u) in edge_use for (u, w), n in edge_use.items())
        if closed and signed_volume(verts, part) < 0:
            for i in members:
                a, b, c = tris[i]
                out[i] = (a, c, b)
            turned += 1
    return out, turned


MAX_REPORT_ITEMS = 20000          # segments kept for highlighting in the 3D scene


class MeshReport:
    """Result of analyze_mesh. Counts, flags and (for highlighting) the problem places as coordinates."""

    def __init__(self):
        self.vertices = self.triangles = self.merged = 0
        self.degenerate = self.duplicates = 0
        self.boundary_edges = self.nonmanifold_edges = self.inconsistent_edges = 0
        self.boundary_loops = self.components = 0
        self.volume = 0.0
        self.closed = self.consistent = self.inverted = False
        self.boundary_segments, self.nonmanifold_segments = [], []
        self.inconsistent_segments, self.degenerate_triangles = [], []

    @property
    def suitable_for_inside(self):
        """The point-in-mesh test (odd / even crossings) needs a closed, manifold mesh without duplicate triangles."""
        return self.closed and self.nonmanifold_edges == 0 and self.duplicates == 0

    @property
    def clean(self):
        return (self.suitable_for_inside and self.degenerate == 0 and self.consistent and not self.inverted)

    def problems(self, name):
        """[(English template, args)] describing every problem found (empty for a clean mesh)."""
        out = []
        if self.triangles == 0:
            return [("Mesh '%s' has no triangles.", (name,))]
        if self.boundary_edges:
            out.append(("Mesh '%s' is open: %d boundary edges in %d loops (domain assignment and clipping by volume "
                        "need a closed mesh).", (name, self.boundary_edges, self.boundary_loops)))
        if self.nonmanifold_edges:
            out.append(("Mesh '%s' has %d non-manifold edges (shared by more than two triangles).",
                        (name, self.nonmanifold_edges)))
        if self.duplicates:
            out.append(("Mesh '%s' has %d duplicate triangles.", (name, self.duplicates)))
        if self.degenerate:
            out.append(("Mesh '%s' has %d degenerate (zero area) triangles.", (name, self.degenerate)))
        if self.inconsistent_edges:
            out.append(("Mesh '%s' has %d edges with conflicting orientation (normals point in different directions).",
                        (name, self.inconsistent_edges)))
        if self.inverted:
            out.append(("Mesh '%s' is inside out (inverted normals).", (name,)))
        return out


def analyze_mesh(verts, tris, tol=None):
    """Topology and quality report of a triangle mesh (MeshReport).

    Vertices closer than tol are treated as one, so the unshared vertices of DXF 3DFACE / STL files do not look like
    open edges. Checks: degenerate triangles (collapsed, zero area, non-finite), duplicate triangles, boundary
    (open) edges and their loops, non-manifold edges, edges with conflicting orientation, connected pieces, the
    signed volume and whether a closed, consistent mesh is inside out."""
    rep = MeshReport()
    rep.vertices, rep.triangles = len(verts), len(tris)
    if not tris:
        return rep
    v, t, rep.merged = weld_vertices(verts, tris, tol)
    size = _bbox_size(v)
    min_area2 = 2e-12 * size * size
    seen, good = set(), []
    for tri in t:
        a, b, c = tri
        if a < 0 or a == b or b == c or a == c or triangle_area2(v, tri) <= min_area2:
            rep.degenerate += 1
            if a >= 0 and len(rep.degenerate_triangles) < MAX_REPORT_ITEMS:
                rep.degenerate_triangles.append((v[a], v[b], v[c]))
            continue
        key = tuple(sorted(tri))
        if key in seen:
            rep.duplicates += 1
            continue
        seen.add(key)
        good.append(tri)
    edges = {}
    for a, b, c in good:
        for u, w in ((a, b), (b, c), (c, a)):
            e = edges.setdefault((u, w) if u < w else (w, u), [0, 0])
            e[0] += 1
            e[1] += 1 if u < w else -1
    parent = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b, c in good:
        parent[find(a)] = find(b)
        parent[find(b)] = find(c)
    rep.components = len({find(i) for tri in good for i in tri})
    boundary_graph = {}
    for (u, w), (count, direction) in edges.items():
        seg = (v[u], v[w])
        if count == 1:
            rep.boundary_edges += 1
            boundary_graph.setdefault(u, []).append(w)
            boundary_graph.setdefault(w, []).append(u)
            if len(rep.boundary_segments) < MAX_REPORT_ITEMS:
                rep.boundary_segments.append(seg)
        elif count > 2:
            rep.nonmanifold_edges += 1
            if len(rep.nonmanifold_segments) < MAX_REPORT_ITEMS:
                rep.nonmanifold_segments.append(seg)
        elif direction != 0:
            rep.inconsistent_edges += 1
            if len(rep.inconsistent_segments) < MAX_REPORT_ITEMS:
                rep.inconsistent_segments.append(seg)
    seen_v, loops = set(), 0
    for start in boundary_graph:
        if start in seen_v:
            continue
        loops += 1
        stack = [start]
        while stack:
            x = stack.pop()
            if x in seen_v:
                continue
            seen_v.add(x)
            stack.extend(boundary_graph[x])
    rep.boundary_loops = loops
    rep.closed = bool(good) and rep.boundary_edges == 0 and rep.nonmanifold_edges == 0
    rep.consistent = rep.inconsistent_edges == 0
    rep.volume = signed_volume(v, good)
    rep.inverted = rep.closed and rep.consistent and rep.volume < 0
    return rep
