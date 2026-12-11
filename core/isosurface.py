"""Isosurface f = 0 by marching tetrahedra (no lookup tables, unambiguous), plus the clean-up and the smoothing of the
resulting mesh (Taubin / Laplacian smoothing with volume control). NumPy is used when available."""
import math

from . import accel, meshquery
from .util import Cancelled

# cube vertices (i, j, k offsets)
_CORNERS = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)]
# decomposition of a cube into 6 tetrahedra around the 0-6 diagonal
_TETS = [(0, 5, 1, 6), (0, 1, 2, 6), (0, 2, 3, 6), (0, 3, 7, 6), (0, 7, 4, 6), (0, 4, 5, 6)]


def marching_tetrahedra(values, nx, ny, nz, origin, spacing):
    """values: flat list of values, index i + nx*(j + ny*k). Inside = value > 0.
    Returns (vertices, triangles)."""
    ox, oy, oz = origin
    sx, sy, sz = spacing
    verts, tris = [], []
    cache = {}

    def node_index(i, j, k):
        return i + nx * (j + ny * k)

    def edge_vertex(a, b):
        key = (a, b) if a < b else (b, a)
        v = cache.get(key)
        if v is not None:
            return v
        va, vb = values[a], values[b]
        d = va - vb
        t = 0.5 if (d == 0 or d != d) else va / d  # guard against NaN / division by zero
        ia, ja, ka = a % nx, (a // nx) % ny, a // (nx * ny)
        ib, jb, kb = b % nx, (b // nx) % ny, b // (nx * ny)
        p = (ox + (ia + t * (ib - ia)) * sx,
             oy + (ja + t * (jb - ja)) * sy,
             oz + (ka + t * (kb - ka)) * sz)
        verts.append(p)
        cache[key] = len(verts) - 1
        return cache[key]

    for k in range(nz - 1):
        for j in range(ny - 1):
            for i in range(nx - 1):
                idx = [node_index(i + o[0], j + o[1], k + o[2]) for o in _CORNERS]
                vals = [values[q] for q in idx]
                pos = [v > 0 for v in vals]
                if all(pos) or not any(pos):
                    continue
                for tet in _TETS:
                    ins = [idx[c] for c in tet if values[idx[c]] > 0]
                    out = [idx[c] for c in tet if not values[idx[c]] > 0]
                    ni = len(ins)
                    if ni == 0 or ni == 4:
                        continue
                    if ni == 1:
                        a = ins[0]
                        tris.append((edge_vertex(a, out[0]), edge_vertex(a, out[1]), edge_vertex(a, out[2])))
                    elif ni == 3:
                        a = out[0]
                        tris.append((edge_vertex(a, ins[0]), edge_vertex(a, ins[1]), edge_vertex(a, ins[2])))
                    else:
                        i1, i2 = ins
                        o1, o2 = out
                        q = (edge_vertex(i1, o1), edge_vertex(i1, o2), edge_vertex(i2, o2), edge_vertex(i2, o1))
                        tris.append((q[0], q[1], q[2]))
                        tris.append((q[0], q[2], q[3]))
    return verts, tris


# ---------------------------------------------------------------- clean-up
def tidy_mesh(verts, tris, spacing):
    """Cleans the marching tetrahedra output: vertices that lie almost on the same grid node (an isosurface passing
    close to a node creates them) are welded, the sliver triangles that collapse are removed and every closed piece
    gets a consistent, outward orientation (the triangles from the different tetrahedron cases are not oriented the
    same way). spacing: the grid spacing (x, y, z)."""
    tol = 1e-4 * min(spacing)
    v, t, _merged = meshquery.weld_vertices(verts, tris, tol)
    size = max(meshquery._bbox_size(v), 1e-12)
    seen, kept = set(), []
    for tri in t:
        a, b, c = tri
        if a < 0 or a == b or b == c or a == c or meshquery.triangle_area2(v, tri) <= 2e-12 * size * size:
            continue
        key = tuple(sorted(tri))
        if key in seen:
            continue
        seen.add(key)
        kept.append(tri)
    kept, _flipped = meshquery.orient_consistently(kept)
    kept, _turned = meshquery.turn_inside_out_pieces(v, kept)
    return v, kept


# ---------------------------------------------------------------- smoothing
def _free_vertices(n, tris):
    """Boolean list: vertices that may move (False on open boundaries, which stay where they are)."""
    use = {}
    for a, b, c in tris:
        for u, w in ((a, b), (b, c), (c, a)):
            key = (u, w) if u < w else (w, u)
            use[key] = use.get(key, 0) + 1
    free = [True] * n
    for (u, w), cnt in use.items():
        if cnt != 2:
            free[u] = free[w] = False
    return free


def _neighbour_lists(n, tris):
    nb = [set() for _ in range(n)]
    for a, b, c in tris:
        nb[a].update((b, c))
        nb[b].update((a, c))
        nb[c].update((a, b))
    return [sorted(s) for s in nb]


def _pass_python(pos, nb, free, factor):
    new = [list(p) for p in pos]
    for i, ns in enumerate(nb):
        if not free[i] or not ns:
            continue
        sx = sy = sz = 0.0
        for j in ns:
            q = pos[j]
            sx += q[0]
            sy += q[1]
            sz += q[2]
        k = float(len(ns))
        p = pos[i]
        new[i][0] = p[0] + factor * (sx / k - p[0])
        new[i][1] = p[1] + factor * (sy / k - p[1])
        new[i][2] = p[2] + factor * (sz / k - p[2])
    return [tuple(p) for p in new]


def smooth_mesh(verts, tris, iterations=10, lam=0.5, mu=-0.53, max_move=None, keep_volume=True, cancelled=None):
    """Taubin smoothing (a shrinking step lam followed by an inflating step mu per iteration) of a triangle mesh.

    Plain Laplacian smoothing shrinks bodies; the lam / mu pair nearly cancels that, and for a closed mesh the small
    remaining volume change is removed by moving all vertices along their normals (keep_volume). Vertices on open
    boundaries do not move. max_move limits how far any vertex may end up from where it was (e.g. half a grid cell,
    so contacts with the data stay put).

    Returns (verts, info) with info = {'volume_before', 'volume_after', 'volume_change' (relative), 'max_move',
    'closed', 'iterations'}."""
    n = len(verts)
    info = {"volume_before": 0.0, "volume_after": 0.0, "volume_change": 0.0, "max_move": 0.0, "closed": False,
            "iterations": 0}
    if n == 0 or not tris or iterations <= 0:
        return list(verts), info
    if not (0.0 < lam <= 1.0 and -1.0 <= mu < 0.0):
        raise ValueError("Smoothing factors: 0 < lambda <= 1 and -1 <= mu < 0.")
    free = _free_vertices(n, tris)
    closed = all(free)
    info["closed"] = closed
    v0 = meshquery.signed_volume(verts, tris)
    info["volume_before"] = v0
    pos = [tuple(p) for p in verts]
    np = accel.np_or_none()
    if np is not None:
        try:
            pos = _smooth_numpy(np, pos, tris, free, iterations, lam, mu, cancelled)
        except Cancelled:
            raise
        except Exception as exc:  # noqa: BLE001 - fallback: pure Python
            accel.note_fallback("smoothing", exc)
            pos = None
    if np is None or pos is None:
        pos = [tuple(p) for p in verts]
        nb = _neighbour_lists(n, tris)
        for _ in range(iterations):
            if cancelled and cancelled():
                raise Cancelled()
            pos = _pass_python(pos, nb, free, lam)
            pos = _pass_python(pos, nb, free, mu)
    if closed and keep_volume and abs(v0) > 1e-18:
        for _ in range(4):                                      # a few corrections: the first one is nearly exact
            v1 = meshquery.signed_volume(pos, tris)
            if abs(v1 - v0) <= 1e-5 * abs(v0):
                break
            area = sum(meshquery.triangle_area2(pos, t) for t in tris) / 2.0
            if area <= 0:
                break
            d = (v0 - v1) / area
            normals = meshquery.vertex_normals(pos, tris)
            pos = [(p[0] + d * nrm[0], p[1] + d * nrm[1], p[2] + d * nrm[2]) for p, nrm in zip(pos, normals, strict=False)]
    if max_move is not None and max_move > 0:
        limited = []
        for p, q in zip(verts, pos, strict=False):
            dx, dy, dz = q[0] - p[0], q[1] - p[1], q[2] - p[2]
            dist = math.sqrt(dx * dx + dy * dy + dz * dz)
            if dist > max_move:
                k = max_move / dist
                q = (p[0] + dx * k, p[1] + dy * k, p[2] + dz * k)
            limited.append(q)
        pos = limited
    info["volume_after"] = meshquery.signed_volume(pos, tris)
    info["volume_change"] = (info["volume_after"] - v0) / v0 if abs(v0) > 1e-18 else 0.0
    info["max_move"] = max(math.dist(p, q) for p, q in zip(verts, pos, strict=False))
    info["iterations"] = iterations
    return pos, info


def _smooth_numpy(np, pos, tris, free, iterations, lam, mu, cancelled):
    n = len(pos)
    t = np.asarray(tris, dtype=np.int64)
    pairs = np.concatenate([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]])
    pairs = np.unique(np.sort(pairs, axis=1), axis=0)
    i = np.concatenate([pairs[:, 0], pairs[:, 1]])
    j = np.concatenate([pairs[:, 1], pairs[:, 0]])
    deg = np.bincount(i, minlength=n).astype(float)
    movable = np.asarray(free, dtype=bool) & (deg > 0)
    safe = np.where(deg > 0, deg, 1.0)
    P = np.asarray(pos, dtype=float)
    for _ in range(iterations):
        if cancelled and cancelled():
            raise Cancelled()
        for factor in (lam, mu):
            avg = np.stack([np.bincount(i, weights=P[j, ax], minlength=n) / safe for ax in range(3)], axis=1)
            P = P + factor * np.where(movable[:, None], avg - P, 0.0)
    return [tuple(row) for row in P.tolist()]
