"""Point-in-mesh test for closed triangle meshes (ray casting along +X with a Y/Z bucket index)."""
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
