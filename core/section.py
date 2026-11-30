"""Vertical geological sections: a vertical "curtain" below the digitised trace,
clipped from above by the topography."""
import bisect
import math


class SectionData:
    def __init__(self, name, color, trace, samples, zbottom):
        self.name = name
        self.color = color
        self.trace = trace            # [(x,y,z)] points entered by the user
        self.samples = samples        # [(u, x, y, ztop)]
        self.zbottom = zbottom
        self._cum = [0.0]
        for a, b in zip(trace, trace[1:]):
            self._cum.append(self._cum[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))

    @property
    def length(self):
        return self._cum[-1]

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
    for a, b in zip(clean, clean[1:]):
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
