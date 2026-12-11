"""Software Z-buffer / A-buffer rasteriser for the 3D viewer (NumPy; no Qt, no QGIS).

Why: the painter's algorithm sorts whole triangles by their centre depth, which is wrong where bodies intersect or
overlap (contacts of geological bodies, boreholes in a surface, sections). Here every pixel keeps the true nearest
surface:

* opaque triangles go to a classic Z-buffer (nearest fragment per pixel),
* translucent triangles are kept as per-pixel fragment lists, sorted by depth and blended front to back
  (an A-buffer: the exact, order independent result that depth peeling approximates),
* lines (boreholes, outlines) become screen-space ribbons that take part in the same depth test.

Also here: clipping of triangles and segments by planes (the interactive X / Y / Z clipping planes and the camera's
near plane). Triangles are really cut (not just dropped), so the inside of a closed body can be inspected.

Everything raises ZBufferUnavailable when NumPy is missing or the scene is too large, and the viewer then falls back
to the painter's algorithm."""
from . import accel

MAX_PRIMITIVES = 1500000          # triangles + 2 per line segment
MAX_FRAGMENTS = 8000000           # translucent fragments kept at once
MAX_PIXEL_TESTS = 150000000       # sum of the bounding box areas of all triangles
OPAQUE_ALPHA = 0.999
NEAR_EPS = 1e-9


class ZBufferUnavailable(Exception):
    """NumPy is not available, or the scene is too large for the software Z-buffer."""


def available():
    return accel.np_or_none() is not None


def _np():
    np = accel.np_or_none()
    if np is None:
        raise ZBufferUnavailable("NumPy is not available.")
    return np


# ---------------------------------------------------------------- clipping by planes
def _roll(np, tris, d, k):
    """Rotates every triangle (and its distances) so that vertex k comes first."""
    idx = (k[:, None] + np.arange(3)[None, :]) % 3
    return np.take_along_axis(tris, idx[:, :, None], axis=1), np.take_along_axis(d, idx, axis=1)


def clip_triangles(tris, ids, planes):
    """Cuts triangles by planes. tris (T, 3, D): x, y, z and optionally D - 3 more per-vertex attributes (for example
    normals) that are interpolated at the cut; ids (T,) source index of every triangle.

    planes: [(normal, offset, emit_cut)]; a point p is kept when normal . p - offset >= 0. Returns (tris, ids, cuts)
    where cuts (S, 2, 3) are the segments in which planes with emit_cut cross the surface (the cut outline)."""
    np = _np()
    cuts = []
    for normal, offset, emit in planes:
        if tris.shape[0] == 0:
            break
        n = np.asarray(normal, dtype=float)
        d = tris[:, :, :3] @ n - offset                         # (T, 3) signed distances
        inside = d >= 0
        nin = inside.sum(axis=1)
        parts, part_ids = [tris[nin == 3]], [ids[nin == 3]]
        m1 = nin == 1                                           # one vertex kept: a smaller triangle
        if m1.any():
            t, dd = _roll(np, tris[m1], d[m1], inside[m1].argmax(axis=1))
            a, b, c = t[:, 0], t[:, 1], t[:, 2]
            pb = a + (dd[:, 0] / (dd[:, 0] - dd[:, 1]))[:, None] * (b - a)
            pc = a + (dd[:, 0] / (dd[:, 0] - dd[:, 2]))[:, None] * (c - a)
            parts.append(np.stack([a, pb, pc], axis=1))
            part_ids.append(ids[m1])
            if emit:
                cuts.append(np.stack([pb, pc], axis=1)[:, :, :3])
        m2 = nin == 2                                           # one vertex cut off: a quadrilateral = 2 triangles
        if m2.any():
            t, dd = _roll(np, tris[m2], d[m2], (~inside[m2]).argmax(axis=1))
            o, p, q = t[:, 0], t[:, 1], t[:, 2]
            i1 = o + (dd[:, 0] / (dd[:, 0] - dd[:, 1]))[:, None] * (p - o)
            i2 = o + (dd[:, 0] / (dd[:, 0] - dd[:, 2]))[:, None] * (q - o)
            parts.append(np.stack([p, q, i2], axis=1))
            parts.append(np.stack([p, i2, i1], axis=1))
            part_ids.append(ids[m2])
            part_ids.append(ids[m2])
            if emit:
                cuts.append(np.stack([i1, i2], axis=1)[:, :, :3])
        tris = np.concatenate(parts, axis=0)
        ids = np.concatenate(part_ids, axis=0)
    cut = np.concatenate(cuts, axis=0) if cuts else np.zeros((0, 2, 3))
    return tris, ids, cut


def clip_segments(segs, planes, ids=None):
    """Cuts line segments (S, 2, 3) by the same planes; returns (segs, ids). Segments outside are dropped."""
    np = _np()
    if ids is None:
        ids = np.arange(segs.shape[0])
    for normal, offset, _emit in planes:
        if segs.shape[0] == 0:
            break
        d = segs @ np.asarray(normal, dtype=float) - offset     # (S, 2)
        in0, in1 = d[:, 0] >= 0, d[:, 1] >= 0
        keep = in0 | in1
        segs, d, in0, in1, ids = segs[keep].copy(), d[keep], in0[keep], in1[keep], ids[keep]
        both = in0 & in1
        if both.all():
            continue
        denom = d[:, 0] - d[:, 1]
        denom[both] = 1.0
        t = d[:, 0] / denom
        p = segs[:, 0] + t[:, None] * (segs[:, 1] - segs[:, 0])
        cut0, cut1 = ~in0, ~in1
        segs[cut0, 0] = p[cut0]
        segs[cut1, 1] = p[cut1]
    return segs, ids


# ---------------------------------------------------------------- camera and shading
def project(points, cam):
    """World points (N, 3) -> (screen x, screen y, depth along the view direction) arrays."""
    np = _np()
    v = points - np.asarray(cam["pos"], dtype=float)
    zc = v @ np.asarray(cam["fwd"], dtype=float)
    zs = np.maximum(zc, NEAR_EPS)
    sx = cam["cx"] + cam["f"] * (v @ np.asarray(cam["right"], dtype=float)) / zs
    sy = cam["cy"] - cam["f"] * (v @ np.asarray(cam["up"], dtype=float)) / zs
    return sx, sy, zc


def near_plane(cam, near):
    """The camera's near plane in the form used by clip_triangles (keeps what is in front of it)."""
    fwd = tuple(cam["fwd"])
    off = sum(f * p for f, p in zip(fwd, cam["pos"], strict=False)) + near
    return fwd, off, False


def shade(tris, rgb, alpha, fwd, ambient=0.45):
    """Flat shading: straight RGBA (T, 4) in 0..1. rgb is (3,) or (T, 3) in 0..255, alpha a number or (T,).

    The face is lit by how directly it faces the camera (two sided), like the painter's version."""
    np = _np()
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    ln = np.sqrt((n * n).sum(axis=1))
    ln[ln == 0] = 1.0
    k = ambient + (1.0 - ambient) * np.abs(n @ np.asarray(fwd, dtype=float)) / ln
    out = np.empty((tris.shape[0], 4))
    out[:, :3] = np.asarray(rgb, dtype=float) / 255.0 * np.minimum(k, 1.0)[:, None]
    out[:, 3] = alpha
    return out


def shade_smooth(tris, rgb, alpha, fwd, smooth, ambient=0.45):
    """Gouraud shading: straight RGBA per vertex (T, 3, 4). tris (T, 3, 6) = x, y, z + vertex normal.

    Triangles with smooth False use their face normal for all three vertices (flat shading), the others the
    interpolated, renormalised vertex normals."""
    np = _np()
    f = np.asarray(fwd, dtype=float)
    p = tris[:, :, :3]
    face = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    fl = np.sqrt((face * face).sum(axis=1))
    fl[fl == 0] = 1.0
    face = face / fl[:, None]
    vn = tris[:, :, 3:6]
    vl = np.sqrt((vn * vn).sum(axis=2))
    vl[vl == 0] = 1.0
    vn = vn / vl[:, :, None]
    nrm = np.where(np.asarray(smooth, dtype=bool)[:, None, None], vn, face[:, None, :])
    k = np.minimum(ambient + (1.0 - ambient) * np.abs(nrm @ f), 1.0)                 # (T, 3)
    out = np.empty((tris.shape[0], 3, 4))
    out[:, :, :3] = np.asarray(rgb, dtype=float)[:, None, :] / 255.0 * k[:, :, None]
    out[:, :, 3] = np.asarray(alpha, dtype=float)[:, None]
    return out


# ---------------------------------------------------------------- rasterising
def _ribbons(np, sx, sy, zi, width, rgba, scale, bias):
    """Line segments (screen space) -> triangles of a ribbon `width` px wide with square ends."""
    dx, dy = sx[:, 1] - sx[:, 0], sy[:, 1] - sy[:, 0]
    ln = np.sqrt(dx * dx + dy * dy)
    ok = ln > 1e-9
    ux, uy = np.where(ok, dx / np.where(ok, ln, 1.0), 1.0), np.where(ok, dy / np.where(ok, ln, 1.0), 0.0)
    h = np.maximum(width * scale, 1.0) / 2.0
    ax, ay = sx[:, 0] - ux * h, sy[:, 0] - uy * h               # extended ends close the gaps between segments
    bx, by = sx[:, 1] + ux * h, sy[:, 1] + uy * h
    nx, ny = -uy * h, ux * h
    z0, z1 = zi[:, 0] / (1.0 - bias), zi[:, 1] / (1.0 - bias)   # a small bias toward the camera
    c0 = np.stack([ax + nx, ay + ny], axis=1)
    c1 = np.stack([ax - nx, ay - ny], axis=1)
    c2 = np.stack([bx + nx, by + ny], axis=1)
    c3 = np.stack([bx - nx, by - ny], axis=1)
    xy = np.concatenate([np.stack([c0, c1, c2], axis=1), np.stack([c1, c3, c2], axis=1)], axis=0)
    zz = np.concatenate([np.stack([z0, z0, z1], axis=1), np.stack([z0, z1, z1], axis=1)], axis=0)
    col = np.concatenate([rgba, rgba], axis=0)
    keep = np.concatenate([ok, ok])
    return xy[keep], zz[keep], col[keep]


def _fragments(np, X, Y, ZI, ix0, iy0, ix1, iy1, area, idx, width):
    """Yields (pixel index, depth, triangle index, w0, w1) arrays for the triangles `idx` (w = barycentric weights)."""
    bw = ix1[idx] - ix0[idx] + 1
    bh = iy1[idx] - iy0[idx] + 1
    size = np.maximum(bw, bh)
    # triangles are grouped by the size of their bounding box so that each group is rasterised in one array operation
    klass = np.ceil(np.log2(np.maximum(size, 1))).astype(int)
    for kc in np.unique(klass):
        in_class = klass == kc
        sel_all, sizes = idx[in_class], size[in_class]
        if kc > 6:                                               # big triangles one by one (exact bounding box)
            groups = [(sel_all[i:i + 1], int(sizes[i])) for i in range(len(sel_all))]
        else:
            k = 1 << int(kc)
            step = max(1, 1500000 // (k * k))
            groups = [(sel_all[i:i + step], k) for i in range(0, len(sel_all), step)]
        for sel, kk in groups:
            ar = np.arange(kk)
            ox = ix0[sel][:, None, None] + ar[None, None, :]
            oy = iy0[sel][:, None, None] + ar[None, :, None]
            px, py = ox + 0.5, oy + 0.5
            x0, x1, x2 = (X[sel, i][:, None, None] for i in range(3))
            y0, y1, y2 = (Y[sel, i][:, None, None] for i in range(3))
            a = area[sel][:, None, None]
            w0 = ((x1 - px) * (y2 - py) - (x2 - px) * (y1 - py)) / a
            w1 = ((x2 - px) * (y0 - py) - (x0 - px) * (y2 - py)) / a
            w2 = 1.0 - w0 - w1
            m = (w0 >= 0) & (w1 >= 0) & (w2 >= 0) & (ox <= ix1[sel][:, None, None]) & (oy <= iy1[sel][:, None, None])
            if not m.any():
                continue
            zi0, zi1, zi2 = (ZI[sel, i][:, None, None] for i in range(3))
            invz = w0 * zi0 + w1 * zi1 + w2 * zi2
            tri = np.broadcast_to(sel[:, None, None], m.shape)[m]
            yield (oy * width + ox)[m], 1.0 / invz[m], tri, w0[m], w1[m]


def rasterize(width, height, tris, tri_rgba, segs=None, seg_rgba=None, seg_width=None, cam=None, ssaa=1,
              seg_bias=2e-4, max_fragments=MAX_FRAGMENTS):
    """Renders to a premultiplied RGBA float array (height, width, 4), transparent where nothing is drawn.

    tris (T, 3, 3) world triangles that are already clipped to the near plane; tri_rgba (T, 4) straight colour in
    0..1 (alpha < 1 = translucent) - or (T, 3, 4) with a colour per vertex for smooth shading; segs (S, 2, 3) lines with seg_rgba (S, 4) and seg_width (S,) in pixels; cam as for
    project(). ssaa 2 renders at double size and averages (smooth edges)."""
    np = _np()
    s = int(max(1, ssaa))
    W, H = width * s, height * s
    cam = dict(cam)
    cam["cx"], cam["cy"], cam["f"] = cam["cx"] * s, cam["cy"] * s, cam["f"] * s
    n_seg = 0 if segs is None else segs.shape[0]
    if tris.shape[0] + 2 * n_seg > MAX_PRIMITIVES:
        raise ZBufferUnavailable("The scene has too many triangles / lines for the Z-buffer.")
    xs_parts, ys_parts, zi_parts, col_parts = [], [], [], []
    if tris.shape[0]:
        sx, sy, zc = project(tris.reshape(-1, 3), cam)
        xs_parts.append(sx.reshape(-1, 3))
        ys_parts.append(sy.reshape(-1, 3))
        zi_parts.append(1.0 / np.maximum(zc, NEAR_EPS).reshape(-1, 3))
        col_parts.append(tri_rgba)
    smooth = tri_rgba.ndim == 3
    if n_seg:
        sx, sy, zc = project(segs.reshape(-1, 3), cam)
        xy, zz, col = _ribbons(np, sx.reshape(-1, 2), sy.reshape(-1, 2), 1.0 / np.maximum(zc, NEAR_EPS).reshape(-1, 2),
                               np.asarray(seg_width, dtype=float), seg_rgba, s, seg_bias)
        if xy.shape[0]:
            if smooth:
                col = np.repeat(col[:, None, :], 3, axis=1)
            xs_parts.append(xy[:, :, 0])
            ys_parts.append(xy[:, :, 1])
            zi_parts.append(zz)
            col_parts.append(col)
    out = np.zeros((H, W, 4), dtype=np.float32)
    if not xs_parts:
        return out
    X, Y = np.concatenate(xs_parts), np.concatenate(ys_parts)
    ZI, RGBA = np.concatenate(zi_parts), np.concatenate(col_parts)
    area = (X[:, 1] - X[:, 0]) * (Y[:, 2] - Y[:, 0]) - (X[:, 2] - X[:, 0]) * (Y[:, 1] - Y[:, 0])
    ix0 = np.maximum(np.ceil(X.min(axis=1) - 0.5), 0).astype(np.int64)
    ix1 = np.minimum(np.floor(X.max(axis=1) - 0.5), W - 1).astype(np.int64)
    iy0 = np.maximum(np.ceil(Y.min(axis=1) - 0.5), 0).astype(np.int64)
    iy1 = np.minimum(np.floor(Y.max(axis=1) - 0.5), H - 1).astype(np.int64)
    valid = (ix1 >= ix0) & (iy1 >= iy0) & (np.abs(area) > 1e-12)
    tests = ((ix1 - ix0 + 1) * (iy1 - iy0 + 1))[valid].sum()
    if tests > MAX_PIXEL_TESTS * s * s:
        raise ZBufferUnavailable("The triangles cover too many pixels for the Z-buffer.")
    alpha_all = RGBA[:, 0, 3] if smooth else RGBA[:, 3]
    opaque = alpha_all >= OPAQUE_ALPHA

    def colour_at(tri, w0, w1):
        """Straight RGB of fragments: the flat triangle colour, or the barycentric mix of the vertex colours."""
        if not smooth:
            return RGBA[tri, :3]
        w2 = 1.0 - w0 - w1
        return (RGBA[tri, 0, :3] * w0[:, None] + RGBA[tri, 1, :3] * w1[:, None] + RGBA[tri, 2, :3] * w2[:, None])

    zbuf = np.full(H * W, np.inf)
    tbuf = np.full(H * W, -1, dtype=np.int64)
    w0buf = np.zeros(H * W, dtype=np.float32)
    w1buf = np.zeros(H * W, dtype=np.float32)
    # 1. opaque triangles: nearest fragment per pixel
    for pix, depth, tri, fw0, fw1 in _fragments(np, X, Y, ZI, ix0, iy0, ix1, iy1, area,
                                                np.nonzero(valid & opaque)[0], W):
        order = np.lexsort((depth, pix))
        ps = pix[order]
        first = order[np.concatenate([[True], ps[1:] != ps[:-1]])]
        p1, d1 = pix[first], depth[first]
        closer = d1 < zbuf[p1]
        pc = p1[closer]
        zbuf[pc] = d1[closer]
        tbuf[pc] = tri[first][closer]
        w0buf[pc] = fw0[first][closer]
        w1buf[pc] = fw1[first][closer]
    # 2. translucent triangles: only fragments in front of the opaque surface are kept
    fp, fd, ft, fa, fb, count = [], [], [], [], [], 0
    for pix, depth, tri, fw0, fw1 in _fragments(np, X, Y, ZI, ix0, iy0, ix1, iy1, area,
                                                np.nonzero(valid & ~opaque)[0], W):
        vis = depth < zbuf[pix]
        if not vis.any():
            continue
        fp.append(pix[vis].astype(np.int32))
        fd.append(depth[vis].astype(np.float32))
        ft.append(tri[vis].astype(np.int32))
        fa.append(fw0[vis].astype(np.float32))
        fb.append(fw1[vis].astype(np.float32))
        count += int(vis.sum())
        if count > max_fragments:
            raise ZBufferUnavailable("Too many translucent fragments for the Z-buffer.")
    # 3. composite: translucent layers front to back over the opaque colour
    img = np.zeros((H * W, 4), dtype=np.float64)
    hit = tbuf >= 0
    img[hit, :3] = colour_at(tbuf[hit], w0buf[hit].astype(np.float64), w1buf[hit].astype(np.float64))
    img[hit, 3] = 1.0
    if fp:
        pix, depth, tri = np.concatenate(fp), np.concatenate(fd), np.concatenate(ft)
        fw0, fw1 = np.concatenate(fa), np.concatenate(fb)
        order = np.lexsort((depth, pix))
        pix, tri, fw0, fw1 = pix[order], tri[order], fw0[order].astype(np.float64), fw1[order].astype(np.float64)
        alpha = np.minimum(alpha_all[tri], OPAQUE_ALPHA)
        frag_rgb = colour_at(tri, fw0, fw1)
        logs = np.log1p(-alpha)
        cs = np.cumsum(logs)
        ex = cs - logs
        starts = np.concatenate([[True], pix[1:] != pix[:-1]])
        base = ex[np.maximum.accumulate(np.where(starts, np.arange(len(pix)), 0))]
        weight = alpha * np.exp(ex - base)                      # alpha * transmittance of the layers in front
        trans = np.exp(np.bincount(pix, weights=logs, minlength=H * W))   # what is left for the opaque colour
        acc = np.zeros((H * W, 4))
        for ch in range(3):
            acc[:, ch] = np.bincount(pix, weights=weight * frag_rgb[:, ch], minlength=H * W)
        acc[:, 3] = np.bincount(pix, weights=weight, minlength=H * W)
        img = acc + img * trans[:, None]
    out = img.reshape(H, W, 4).astype(np.float32)
    if s > 1:
        out = out.reshape(height, s, width, s, 4).mean(axis=(1, 3))
    return out


def to_rgba8(img):
    """Premultiplied float RGBA (H, W, 4) -> contiguous uint8 bytes in RGBA order."""
    np = _np()
    return np.ascontiguousarray(np.clip(img * 255.0 + 0.5, 0, 255).astype(np.uint8))
