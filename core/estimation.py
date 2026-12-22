"""Grade estimation in a block model: inverse distance weighting (IDW), nearest sample (NN) and ordinary kriging (OK).

All methods can use an anisotropic search ellipsoid (core/anisotropy.py): coordinates are transformed so that the
ellipsoid becomes a sphere, then the isotropic algorithms run unchanged.
IDW has two implementations of the same algorithm: NumPy (batched distance matrices) when available and enabled,
otherwise pure Python with a spatial hash; both give identical results. Kriging searches neighbours in pure Python
and solves the small systems with NumPy when available (pure Python Gauss elimination otherwise)."""
import heapq
import math

from . import accel
from .util import Cancelled


def estimate_idw(model, samples, field, power=2.0, radius=50.0, min_samples=2, max_samples=12,
                 restrict_domain=False, domain_attr="lithology", progress=None, cancelled=None, ellipsoid=None):
    """Writes model.attributes[field] (float or None) and model.attributes[field + '_n'] (samples used).

    samples: [(x, y, z, value, domain)] - values must already have the top cut applied.
    Only active blocks are estimated. With restrict_domain, a block with a non-empty domain only uses samples of
    the same domain (no interpolation across a geological contact). ellipsoid: optional anisotropic search
    (radius is then the major range)."""
    if not (power > 0 and radius > 0):
        raise ValueError("IDW power and search radius must be positive.")
    if power > 50:
        raise ValueError("IDW power above 50 is not meaningful (the weights would overflow).")
    if min_samples < 1 or max_samples < min_samples:
        raise ValueError("Samples: min must be >= 1 and max must be >= min.")
    g = model.grid
    n = g.total_blocks
    active = model.attributes["active"]
    doms = model.attributes.get(domain_attr) if restrict_domain else None
    idxs = [i for i in range(n) if active[i]]
    centers = []
    for i in idxs:
        ix, iy, iz = g.ijk(i)
        centers.append(g.center(ix, iy, iz))
    block_dom = [doms[i] for i in idxs] if doms is not None else None
    centers, samples = _apply_ellipsoid(centers, samples, ellipsoid)
    values = [None] * n
    counts = [0] * n
    if samples:
        np = accel.np_or_none()
        done = False
        if np is not None and len(samples) <= 50000:
            try:
                res = _estimate_numpy(np, centers, block_dom, samples, power, radius, min_samples, max_samples,
                                      progress, cancelled)
                done = True
            except Cancelled:
                raise
            except Exception as exc:  # noqa: BLE001 - fallback: pure Python
                accel.note_fallback("IDW", exc)
        if not done:
            res = _estimate_python(centers, block_dom, samples, power, radius, min_samples, max_samples,
                                   progress, cancelled)
        for i, (v, c) in zip(idxs, res, strict=False):
            values[i] = v
            counts[i] = c
    model.attributes[field] = values
    model.attributes[field + "_n"] = counts
    if progress:
        progress(1.0)
    return sum(1 for v in values if v is not None)


def _finite_samples(samples):
    """Samples with a non-finite coordinate or value are dropped (NumPy and pure Python would treat them differently)."""
    return [s for s in samples if math.isfinite(s[0]) and math.isfinite(s[1]) and math.isfinite(s[2])
            and math.isfinite(s[3])]


def _apply_ellipsoid(centers, samples, ellipsoid):
    """Transforms block centres and sample positions so that the search ellipsoid becomes a sphere."""
    samples = _finite_samples(samples)
    if ellipsoid is None or ellipsoid.is_isotropic:          # a pure rotation keeps all distances
        return centers, samples
    new_centers = ellipsoid.transform(centers)
    moved = ellipsoid.transform([(s[0], s[1], s[2]) for s in samples])
    return new_centers, [(p[0], p[1], p[2], s[3], s[4]) for p, s in zip(moved, samples, strict=False)]


def estimate_nn(model, samples, field, radius=50.0, restrict_domain=False, domain_attr="lithology",
                progress=None, cancelled=None, ellipsoid=None):
    """Nearest neighbour: every block gets the value of the nearest sample inside the search radius.

    A quick control of the other methods (declustered, unsmoothed). Same output attributes as estimate_idw."""
    return estimate_idw(model, samples, field, 1.0, radius, 1, 1, restrict_domain, domain_attr, progress, cancelled,
                        ellipsoid)


def estimate_ok(model, samples, field, variogram, radius=50.0, min_samples=2, max_samples=12,
                restrict_domain=False, domain_attr="lithology", progress=None, cancelled=None, ellipsoid=None):
    """Ordinary kriging at block centres (point kriging).

    Writes model.attributes[field], [field + '_n'] (samples used) and [field + '_kv'] (kriging variance).
    variogram: core.variogram.Variogram (its range is measured in the transformed space, i.e. the major range)."""
    if not radius > 0:
        raise ValueError("Search radius must be positive.")
    if min_samples < 1 or max_samples < min_samples:
        raise ValueError("Samples: min must be >= 1 and max must be >= min.")
    g = model.grid
    n = g.total_blocks
    active = model.attributes["active"]
    doms = model.attributes.get(domain_attr) if restrict_domain else None
    idxs = [i for i in range(n) if active[i]]
    centers = [g.center(*g.ijk(i)) for i in idxs]
    block_dom = [doms[i] for i in idxs] if doms is not None else None
    centers, samples = _apply_ellipsoid(centers, samples, ellipsoid)
    values, counts, kvar = [None] * n, [0] * n, [None] * n
    if samples:
        np = accel.np_or_none()
        for q, (found, i) in enumerate(zip(_neighbours(centers, block_dom, samples, radius, max_samples,
                                                       cancelled), idxs, strict=False)):
            if progress and q % 200 == 0:
                progress(q / max(1, len(idxs)))
            counts[i] = len(found)
            if len(found) < min_samples:
                continue
            res = _krige_one(np, centers[q], [samples[k] for k in found], variogram)
            if res is not None:
                values[i], kvar[i] = res
    model.attributes[field] = values
    model.attributes[field + "_n"] = counts
    model.attributes[field + "_kv"] = kvar
    if progress:
        progress(1.0)
    return sum(1 for v in values if v is not None)


def _neighbours(centers, block_dom, samples, radius, max_n, cancelled):
    """For every centre: indices of the nearest samples within the radius (nearest first, at most max_n)."""
    cell = radius
    r2 = radius * radius
    hashed = {}
    for k, (x, y, z, _v, _d) in enumerate(samples):
        hashed.setdefault((int(math.floor(x / cell)), int(math.floor(y / cell)), int(math.floor(z / cell))),
                          []).append(k)
    for q, (cx, cy, cz) in enumerate(centers):
        if cancelled and q % 200 == 0 and cancelled():
            raise Cancelled()
        bi, bj, bk = int(math.floor(cx / cell)), int(math.floor(cy / cell)), int(math.floor(cz / cell))
        want = block_dom[q] if block_dom is not None and block_dom[q] else None
        cand = []
        for a in (bi - 1, bi, bi + 1):
            for b in (bj - 1, bj, bj + 1):
                for c in (bk - 1, bk, bk + 1):
                    for k in hashed.get((a, b, c), ()):
                        x, y, z, _v, d = samples[k]
                        if want is not None and d != want:
                            continue
                        d2 = (x - cx) ** 2 + (y - cy) ** 2 + (z - cz) ** 2
                        if d2 <= r2:
                            cand.append((d2, k))
        yield [k for _, k in heapq.nsmallest(max_n, cand)]


def _krige_one(np, centre, near, variogram):
    """(estimate, kriging variance) for one block, or None when the system is singular."""
    m = len(near)
    pts = [(s[0], s[1], s[2]) for s in near]
    vals = [s[3] for s in near]
    c0 = variogram.cov(0.0)
    jitter = 1e-9 * c0
    rhs = [variogram.cov(math.dist(p, centre)) for p in pts]
    mat = [[(c0 + jitter) if i == j else variogram.cov(math.dist(pts[i], pts[j])) for j in range(m)] + [1.0]
           for i in range(m)]
    mat.append([1.0] * m + [0.0])
    vec = rhs + [1.0]
    sol = None
    if np is not None:
        try:
            sol = np.linalg.solve(np.asarray(mat, dtype=float), np.asarray(vec, dtype=float)).tolist()
        except np.linalg.LinAlgError:
            sol = None
        except Exception as exc:  # noqa: BLE001 - fallback: pure Python
            accel.note_fallback("kriging", exc)
            sol = _solve(mat, vec)
    else:
        sol = _solve(mat, vec)
    if sol is None:
        return None
    w, mu = sol[:m], sol[m]
    est = math.fsum(wi * vi for wi, vi in zip(w, vals, strict=False))
    var = max(0.0, c0 - math.fsum(wi * ri for wi, ri in zip(w, rhs, strict=False)) - mu)
    return est, var


def _solve(a, b):
    """Gauss elimination with partial pivoting; None for a (near) singular matrix."""
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for col in range(n):
        piv = col
        for r in range(col + 1, n):
            if abs(m[r][col]) > abs(m[piv][col]):
                piv = r
        if abs(m[piv][col]) < 1e-14:
            return None
        m[col], m[piv] = m[piv], m[col]
        for r in range(col + 1, n):
            f = m[r][col] / m[col][col]
            if f:
                for c in range(col, n + 1):
                    m[r][c] -= f * m[col][c]
    x = [0.0] * n
    for r in range(n - 1, -1, -1):
        x[r] = (m[r][n] - sum(m[r][c] * x[c] for c in range(r + 1, n))) / m[r][r]
    return x


def _weights_value(d2_list, vals, power):
    if len(vals) == 1:
        return vals[0]                                   # exact (no rounding of w * v / w)
    nearest = min(range(len(d2_list)), key=d2_list.__getitem__)
    if d2_list[nearest] < 1e-18:
        return vals[nearest]
    half = power / 2.0
    dmin = d2_list[nearest]
    sw = swz = 0.0
    for d2, v in zip(d2_list, vals, strict=False):
        w = (dmin / d2) ** half              # weights relative to the nearest sample: no overflow / underflow to 0
        sw += w
        swz += w * v
    return swz / sw


def _estimate_python(centers, block_dom, samples, power, radius, min_n, max_n, progress, cancelled):
    cell = radius
    r2 = radius * radius
    hashed = {}
    for k, (x, y, z, _v, _d) in enumerate(samples):
        hashed.setdefault((int(math.floor(x / cell)), int(math.floor(y / cell)), int(math.floor(z / cell))),
                          []).append(k)
    out = []
    total = len(centers)
    for q, (cx, cy, cz) in enumerate(centers):
        if cancelled and q % 200 == 0 and cancelled():
            raise Cancelled()
        if progress and q % 500 == 0:
            progress(q / max(1, total))
        bi, bj, bk = int(math.floor(cx / cell)), int(math.floor(cy / cell)), int(math.floor(cz / cell))
        want = block_dom[q] if block_dom is not None and block_dom[q] else None
        cand = []
        for a in (bi - 1, bi, bi + 1):
            for b in (bj - 1, bj, bj + 1):
                for c in (bk - 1, bk, bk + 1):
                    for k in hashed.get((a, b, c), ()):
                        x, y, z, v, d = samples[k]
                        if want is not None and d != want:
                            continue
                        d2 = (x - cx) ** 2 + (y - cy) ** 2 + (z - cz) ** 2
                        if d2 <= r2:
                            cand.append((d2, v))
        if len(cand) < min_n:
            out.append((None, len(cand)))
            continue
        best = heapq.nsmallest(max_n, cand)
        out.append((_weights_value([d for d, _ in best], [v for _, v in best], power), len(best)))
    return out


def _estimate_numpy(np, centers, block_dom, samples, power, radius, min_n, max_n, progress, cancelled):
    """Blocks are grouped by spatial-hash cell (cell size = search radius); each group is solved with one
    vectorised distance matrix against the samples of the 27 neighbouring cells."""
    S = np.asarray([(s[0], s[1], s[2]) for s in samples], dtype=float)
    V = np.asarray([s[3] for s in samples], dtype=float)
    names = {}
    sd = np.asarray([names.setdefault(s[4], len(names)) for s in samples], dtype=int)
    C = np.asarray(centers, dtype=float).reshape(-1, 3)
    bd = None
    if block_dom is not None:
        bd = np.asarray([names.get(d, -2) if d else -1 for d in block_dom], dtype=int)   # -1 = no filter
    r2 = radius * radius
    s_cells = np.floor(S / radius).astype(np.int64)
    by_cell = {}
    for k, key in enumerate(map(tuple, s_cells.tolist())):
        by_cell.setdefault(key, []).append(k)
    b_cells = np.floor(C / radius).astype(np.int64)
    groups = {}
    for q, key in enumerate(map(tuple, b_cells.tolist())):
        groups.setdefault(key, []).append(q)
    est_all = [None] * len(C)
    cnt_all = [0] * len(C)
    done = 0
    for (ci, cj, ck), rows_list in groups.items():
        if cancelled and cancelled():
            raise Cancelled()
        cand = []
        for a in (ci - 1, ci, ci + 1):
            for b in (cj - 1, cj, cj + 1):
                for c in (ck - 1, ck, ck + 1):
                    cand.extend(by_cell.get((a, b, c), ()))
        rows = np.asarray(rows_list, dtype=int)
        done += len(rows)
        if progress:
            progress(done / len(C))
        if not cand:
            continue
        cand = np.asarray(cand, dtype=int)
        Cc, Sc, Vc = C[rows], S[cand], V[cand]
        d2 = ((Cc[:, None, :] - Sc[None, :, :]) ** 2).sum(axis=2)
        bad = d2 > r2
        if bd is not None:
            b = bd[rows][:, None]
            bad |= (b != -1) & (sd[cand][None, :] != b)
        d2 = np.where(bad, np.inf, d2)
        m = d2.shape[1]
        if m > max_n:
            pick = np.argpartition(d2, max_n - 1, axis=1)[:, :max_n]
            d2k = np.take_along_axis(d2, pick, axis=1)
            vk = Vc[pick]
        else:
            d2k, vk = d2, np.broadcast_to(Vc, d2.shape)
        ok = np.isfinite(d2k)
        cnt = ok.sum(axis=1)
        safe = np.where(ok, np.maximum(d2k, 1e-18), 1.0)
        dmin = np.where(ok, safe, np.inf).min(axis=1, keepdims=True)
        dmin = np.where(np.isfinite(dmin), dmin, 1.0)
        w = np.where(ok, (dmin / safe) ** (power / 2.0), 0.0)        # relative to the nearest: no overflow
        sw = w.sum(axis=1)
        est = (w * np.where(ok, vk, 0.0)).sum(axis=1) / np.where(sw > 0, sw, 1.0)
        masked = np.where(ok, d2k, np.inf)
        jmin = masked.argmin(axis=1)
        idx = np.arange(len(rows))
        est = np.where(masked[idx, jmin] < 1e-18, vk[idx, jmin], est)    # centre coincides with a sample
        est = np.where(cnt == 1, vk[idx, jmin], est)                     # a single sample: exactly its value
        for q, e_, c_ in zip(rows_list, est.tolist(), cnt.tolist(), strict=False):
            cnt_all[q] = c_
            if c_ >= min_n:
                est_all[q] = e_
    return list(zip(est_all, cnt_all, strict=False))
