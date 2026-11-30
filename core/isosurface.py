"""Isosurface f = 0 by marching tetrahedra (no lookup tables, unambiguous, no numpy)."""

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
