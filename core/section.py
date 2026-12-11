"""Vertical geological sections: a vertical "curtain" below the digitised trace (a straight line or a polyline with
bends), clipped from above by the topography.

Also here: the trace through a chosen line of drillholes, the crossings of two sections (tie-lines) and the
intersection of triangle meshes (geological bodies, grade shells) with the curtain as closed polygons in the
section's (u, z) coordinates, where u is the distance along the trace (the section is unfolded at its bends)."""
import bisect
import math

from . import accel


class SectionData:
    def __init__(self, name, color, trace, samples, zbottom):
        self.name = name
        self.color = color
        self.trace = trace            # [(x,y,z)] points entered by the user
        self.samples = samples        # [(u, x, y, ztop)]
        self.zbottom = zbottom
        self._cum = [0.0]
        for a, b in zip(trace, trace[1:], strict=False):
            self._cum.append(self._cum[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))

    @property
    def length(self):
        return self._cum[-1]

    @property
    def bends(self):
        """Distances along the trace of the bends (the interior vertices of a polyline section)."""
        return list(self._cum[1:-1])

    def strips(self):
        """[(u0, u1, (x, y) start, (x, y) end)] - the straight parts of the trace."""
        return [(self._cum[i], self._cum[i + 1], self.trace[i][:2], self.trace[i + 1][:2])
                for i in range(len(self.trace) - 1)]

    def to_world(self, u, z):
        """(x, y, z) of the section point at distance u along the trace and elevation z (a 2D click -> 3D)."""
        u = min(max(u, 0.0), self.length)
        i = min(bisect.bisect_right(self._cum, u) - 1, len(self.trace) - 2)
        seg = self._cum[i + 1] - self._cum[i]
        t = 0.0 if seg == 0 else (u - self._cum[i]) / seg
        a, b = self.trace[i], self.trace[i + 1]
        return a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]), z

    def mesh(self):
        verts, tris = [], []
        for _, x, y, zt in self.samples:
            verts.append((x, y, zt))
            verts.append((x, y, self.zbottom))
        for i in range(len(self.samples) - 1):
            a = 2 * i
            tris.append((a, a + 1, a + 3))
            tris.append((a, a + 3, a + 2))
        return verts, tris

    def project(self, x, y):
        """Nearest point on the trace: (u, distance)."""
        best = (0.0, float("inf"))
        for i in range(len(self.trace) - 1):
            ax, ay, _ = self.trace[i]
            bx, by, _ = self.trace[i + 1]
            dx, dy = bx - ax, by - ay
            L2 = dx * dx + dy * dy
            t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / L2))
            px, py = ax + t * dx, ay + t * dy
            d = math.hypot(x - px, y - py)
            if d < best[1]:
                best = (self._cum[i] + t * math.sqrt(L2), d)
        return best

    def drill_profile(self, segments, buffer):
        """Hole segments within `buffer` m of the section, projected into (u, z)."""
        out = []
        for p0, p1, val in segments:
            u0, d0 = self.project(p0[0], p0[1])
            u1, d1 = self.project(p1[0], p1[1])
            if d0 <= buffer and d1 <= buffer:
                out.append((u0, p0[2], u1, p1[2], val))
        return out

    def profile_csv(self):
        lines = ["u,x,y,z_top,z_bottom"]
        for u, x, y, zt in self.samples:
            lines.append("%.4f,%.4f,%.4f,%.4f,%.4f" % (u, x, y, zt, self.zbottom))
        return "\n".join(lines)


def build_section(name, trace, depth, color, topo=None, max_samples=300):
    """trace: [(x,y,z)] (at least 2 different points). Section depth = vertical distance
    below the lowest topography point along the trace (see the README)."""
    for p in trace:
        if len(p) != 3 or not all(isinstance(c, (int, float)) and not isinstance(c, bool) and math.isfinite(c)
                                  for c in p):
            raise ValueError("The section trace must contain (x, y, z) points with finite numbers, found: %r" % (p,))
    clean = [trace[0]]
    for p in trace[1:]:
        if math.hypot(p[0] - clean[-1][0], p[1] - clean[-1][1]) > 1e-9:
            clean.append(p)
    if len(clean) < 2:
        raise ValueError("A section needs at least two different points.")
    cum = [0.0]
    for a, b in zip(clean, clean[1:], strict=False):
        cum.append(cum[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
    total = cum[-1]
    step = total / max_samples
    if topo is not None:
        step = max(step, min(topo.dx, topo.dy) / 2.0)
    n = max(1, int(math.ceil(total / step)))
    us = sorted(set([i * total / n for i in range(n + 1)] + cum))
    samples = []
    for u in us:
        i = min(bisect.bisect_right(cum, u) - 1, len(clean) - 2)
        seg = cum[i + 1] - cum[i]
        t = 0.0 if seg == 0 else (u - cum[i]) / seg
        a, b = clean[i], clean[i + 1]
        x, y = a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])
        z = topo.height_at(x, y) if topo is not None else a[2] + t * (b[2] - a[2])
        samples.append((u, x, y, z))
    depth = max(0.0, float(depth))
    zbottom = min(s[3] for s in samples) - depth
    return SectionData(name, color, clean, samples, zbottom)


# ================================================================ trace through drillholes
ORDERS = ("selection", "nearest", "axis")


def trace_through_holes(collars, hole_ids, order="selection"):
    """Section trace [(x, y, z)] through the collars of the chosen holes.

    order: 'selection' keeps the order of hole_ids, 'axis' sorts the holes along the main direction of the group,
    'nearest' starts at the end of that direction and always continues to the nearest unused hole.
    Unknown holes are ignored; at least two different positions are needed."""
    if order not in ORDERS:
        raise ValueError("Unknown order: %r (allowed: %s)" % (order, ", ".join(ORDERS)))
    pts = []
    seen = set()
    for hid in hole_ids:
        if hid in collars and hid not in seen:
            seen.add(hid)
            pts.append(tuple(collars[hid]))
    if len({(round(p[0], 6), round(p[1], 6)) for p in pts}) < 2:
        raise ValueError("Choose at least two holes at different positions.")
    if order == "selection":
        return pts
    mx = sum(p[0] for p in pts) / len(pts)
    my = sum(p[1] for p in pts) / len(pts)
    sxx = sum((p[0] - mx) ** 2 for p in pts)
    syy = sum((p[1] - my) ** 2 for p in pts)
    sxy = sum((p[0] - mx) * (p[1] - my) for p in pts)
    angle = 0.5 * math.atan2(2 * sxy, sxx - syy)                    # direction of the largest spread
    dx, dy = math.cos(angle), math.sin(angle)

    def along(p):
        return (p[0] - mx) * dx + (p[1] - my) * dy

    if order == "axis":
        return sorted(pts, key=along)
    todo = sorted(pts, key=along)
    chain = [todo.pop(0)]
    while todo:
        last = chain[-1]
        k = min(range(len(todo)), key=lambda i: math.hypot(todo[i][0] - last[0], todo[i][1] - last[1]))
        chain.append(todo.pop(k))
    return chain


# ================================================================ crossings of two sections (tie-lines)
def section_crossings(a, b, tol=1e-9):
    """Where the traces of two sections cross in plan: [(u_a, u_b, x, y)] sorted by u_a.

    u_a / u_b are the distances along section a / b. Parallel and overlapping parts do not count. A crossing at a
    bend or at an end is reported once."""
    out = []
    for ua0, ua1, a0, a1 in a.strips():
        for ub0, ub1, b0, b1 in b.strips():
            rx, ry = a1[0] - a0[0], a1[1] - a0[1]
            sx, sy = b1[0] - b0[0], b1[1] - b0[1]
            den = rx * sy - ry * sx
            if abs(den) < 1e-12 * max(1.0, math.hypot(rx, ry) * math.hypot(sx, sy)):
                continue
            qx, qy = b0[0] - a0[0], b0[1] - a0[1]
            t = (qx * sy - qy * sx) / den
            r = (qx * ry - qy * rx) / den
            if -tol <= t <= 1 + tol and -tol <= r <= 1 + tol:
                t, r = min(1.0, max(0.0, t)), min(1.0, max(0.0, r))
                ua, ub = ua0 + t * (ua1 - ua0), ub0 + r * (ub1 - ub0)
                if not any(abs(ua - c[0]) < 1e-6 and abs(ub - c[1]) < 1e-6 for c in out):
                    out.append((ua, ub, a0[0] + t * rx, a0[1] + t * ry))
    return [(ua, ub, x, y) for ua, ub, x, y in sorted(out)]


# ================================================================ meshes cut by the section curtain
MAX_PYTHON_TRIANGLES = 120000        # without NumPy bigger meshes are not cut (it would take too long)


def _plane_segments(np, V, T, strip, size):
    """Segments in which the vertical plane of a strip cuts the triangles: [(key1, key2)] and {key: (u, z)}.

    A key identifies the mesh edge that is cut, so the segments of neighbouring triangles join exactly."""
    u0, _u1, a, b = strip
    length = math.hypot(b[0] - a[0], b[1] - a[1])
    if length <= 0:
        return [], {}                              # a zero length part of the trace has no plane
    dx, dy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
    nx, ny = -dy, dx
    eps = 1e-9 * size
    nv = len(V)
    points, segs = {}, []
    if np is not None:
        d = (V[:, 0] - a[0]) * nx + (V[:, 1] - a[1]) * ny
        d = np.where(np.abs(d) < eps, eps, d)                    # a vertex exactly on the plane counts as in front
        dt = d[T]
        pos = dt > 0
        cnt = pos.sum(axis=1)
        tri_idx = np.nonzero((cnt == 1) | (cnt == 2))[0]
        if tri_idx.size == 0:
            return segs, points
        Tt, Dt, Pt = T[tri_idx], dt[tri_idx], pos[tri_idx]
        ents_tri, ents_key, ents_u, ents_z = [], [], [], []
        for e in range(3):
            i0, i1 = Tt[:, e], Tt[:, (e + 1) % 3]
            m = Pt[:, e] != Pt[:, (e + 1) % 3]
            if not m.any():
                continue
            da, db = Dt[m, e], Dt[m, (e + 1) % 3]
            t = da / (da - db)
            p = V[i0[m]] + t[:, None] * (V[i1[m]] - V[i0[m]])
            ents_tri.append(np.nonzero(m)[0])
            ents_key.append(np.minimum(i0[m], i1[m]) * nv + np.maximum(i0[m], i1[m]))
            ents_u.append(u0 + (p[:, 0] - a[0]) * dx + (p[:, 1] - a[1]) * dy)
            ents_z.append(p[:, 2])
        et, ek = np.concatenate(ents_tri), np.concatenate(ents_key)
        eu, ez = np.concatenate(ents_u), np.concatenate(ents_z)
        order = np.argsort(et, kind="stable")
        et, ek, eu, ez = et[order], ek[order], eu[order], ez[order]
        for k, uu, zz in zip(ek.tolist(), eu.tolist(), ez.tolist(), strict=False):
            points[k] = (uu, zz)
        keys = ek.tolist()
        for i in range(0, len(keys) - 1, 2):
            if et[i] == et[i + 1]:
                segs.append((keys[i], keys[i + 1]))
        return segs, points
    for a_i, b_i, c_i in T:
        tri = (a_i, b_i, c_i)
        ds = []
        for i in tri:
            x = (V[i][0] - a[0]) * nx + (V[i][1] - a[1]) * ny
            ds.append(eps if abs(x) < eps else x)
        flags = [x > 0 for x in ds]
        if all(flags) or not any(flags):
            continue
        ks = []
        for e in range(3):
            i0, i1 = tri[e], tri[(e + 1) % 3]
            if flags[e] == flags[(e + 1) % 3]:
                continue
            t = ds[e] / (ds[e] - ds[(e + 1) % 3])
            p = [V[i0][k] + t * (V[i1][k] - V[i0][k]) for k in range(3)]
            key = min(i0, i1) * nv + max(i0, i1)
            points[key] = (u0 + (p[0] - a[0]) * dx + (p[1] - a[1]) * dy, p[2])
            ks.append(key)
        if len(ks) == 2:
            segs.append((ks[0], ks[1]))
    return segs, points


def _chain(segs, points):
    """Joins segments into polylines: (closed loops, open chains) of (u, z) points."""
    adj = {}
    for k1, k2 in segs:
        if k1 != k2:
            adj.setdefault(k1, []).append(k2)
            adj.setdefault(k2, []).append(k1)
    used, loops, chains = set(), [], []

    def walk(start):
        chain, cur = [start], start
        while True:
            nxt = next((n for n in adj[cur] if (min(cur, n), max(cur, n)) not in used), None)
            if nxt is None:
                return chain
            used.add((min(cur, nxt), max(cur, nxt)))
            chain.append(nxt)
            cur = nxt
            if cur == start:
                return chain

    for start in [k for k, v in adj.items() if len(v) == 1] + list(adj):
        if all((min(start, n), max(start, n)) in used for n in adj[start]):
            continue
        chain = walk(start)
        if len(chain) > 2 and chain[0] == chain[-1]:
            loops.append([points[k] for k in chain[:-1]])
        elif len(chain) > 1:
            chains.append([points[k] for k in chain])
    return loops, chains


def clip_polygon_u(poly, lo, hi):
    """Sutherland-Hodgman clipping of a closed polygon [(u, z)] to lo <= u <= hi; [] when nothing is left."""
    def clip(points, keep, cut):
        out = []
        for i, p in enumerate(points):
            q = points[(i + 1) % len(points)]
            pin, qin = keep(p), keep(q)
            if pin:
                out.append(p)
            if pin != qin:
                out.append(cut(p, q))
        return out

    def cut_at(value):
        def cut(p, q):
            span = q[0] - p[0]
            t = 0.0 if abs(span) < 1e-15 else (value - p[0]) / span      # the points differ in u whenever this is called
            return value, p[1] + (q[1] - p[1]) * t
        return cut

    poly = clip(poly, lambda p: p[0] >= lo, cut_at(lo))
    if poly:
        poly = clip(poly, lambda p: p[0] <= hi, cut_at(hi))
    poly = [p for i, p in enumerate(poly) if i == 0 or math.dist(p, poly[i - 1]) > 1e-9]     # no repeated points
    if len(poly) > 1 and math.dist(poly[0], poly[-1]) <= 1e-9:
        poly.pop()
    return poly if len(poly) >= 3 else []


def clip_polyline_u(points, lo, hi):
    """Pieces of a polyline [(u, z)] inside lo <= u <= hi: [[(u, z), ...]]."""
    pieces, cur = [], []
    for p, q in zip(points, points[1:], strict=False):
        t0, t1 = 0.0, 1.0
        du = q[0] - p[0]
        if abs(du) < 1e-15:
            if not lo <= p[0] <= hi:
                cur = _flush(pieces, cur)
                continue
        else:
            ta, tb = (lo - p[0]) / du, (hi - p[0]) / du
            t0, t1 = max(t0, min(ta, tb)), min(t1, max(ta, tb))
            if t0 >= t1:
                cur = _flush(pieces, cur)
                continue
        a = (p[0] + t0 * du, p[1] + t0 * (q[1] - p[1]))
        b = (p[0] + t1 * du, p[1] + t1 * (q[1] - p[1]))
        if cur and math.dist(cur[-1], a) < 1e-9:
            cur.append(b)
        else:
            _flush(pieces, cur)
            cur = [a, b]
        if t1 < 1.0:
            cur = _flush(pieces, cur)
    _flush(pieces, cur)
    return pieces


def _flush(pieces, cur):
    if len(cur) >= 2:
        pieces.append(cur)
    return []


def mesh_section(section, verts, tris):
    """Intersection of a triangle mesh with the section curtain (all straight parts of a polyline section).

    Returns {'fills': [closed polygons], 'lines': [polylines]} in (u, z). The closed loops of a closed body become
    polygons (clipped to the extent of every straight part, so a body crossing a bend is cut exactly there); the lines
    are the boundary pieces without the artificial cuts at the bends. Meshes that are not closed give lines only for
    the parts that do not close. Raises ValueError for an invalid mesh index."""
    out = {"fills": [], "lines": []}
    if not tris or not verts:
        return out
    np = accel.np_or_none()
    if np is not None:
        V = np.asarray(verts, dtype=float).reshape(-1, 3)
        T = np.asarray(tris, dtype=np.int64).reshape(-1, 3)
        if T.size and (T.min() < 0 or T.max() >= len(V)):
            raise ValueError("The mesh has triangles that point outside its vertex list.")
        size = max(float((V.max(axis=0) - V.min(axis=0)).max()), 1e-12)
    else:
        if len(tris) > MAX_PYTHON_TRIANGLES:
            raise ValueError("The mesh is too large to be cut without NumPy.")
        V, T = verts, tris
        if any(i < 0 or i >= len(V) for t in T for i in t):
            raise ValueError("The mesh has triangles that point outside its vertex list.")
        size = max(max(p[k] for p in V) - min(p[k] for p in V) for k in range(3)) or 1e-12
    for strip in section.strips():
        u0, u1 = strip[0], strip[1]
        segs, points = _plane_segments(np, V, T, strip, size)
        loops, chains = _chain(segs, points)
        for loop in loops:
            out["fills"].extend([poly] for poly in [clip_polygon_u(loop, u0, u1)] if poly)
            out["lines"].extend(clip_polyline_u(loop + [loop[0]], u0, u1))
        for chain in chains:
            out["lines"].extend(clip_polyline_u(chain, u0, u1))
    out["fills"] = [poly[0] for poly in out["fills"]]
    return out
