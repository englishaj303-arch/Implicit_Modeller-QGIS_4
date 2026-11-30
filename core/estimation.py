"""Grade estimation in a block model by inverse distance weighting (IDW).

Two implementations of the same algorithm: NumPy (batched distance matrices) when available and enabled,
otherwise pure Python with a spatial hash. Both give identical results."""
import heapq
import math

from . import accel
from .util import Cancelled


def estimate_idw(model, samples, field, power=2.0, radius=50.0, min_samples=2, max_samples=12,
                 restrict_domain=False, domain_attr="lithology", progress=None, cancelled=None):
    """Writes model.attributes[field] (float or None) and model.attributes[field + '_n'] (samples used).

    samples: [(x, y, z, value, domain)] - values must already have the top cut applied.
    Only active blocks are estimated. With restrict_domain, a block with a non-empty domain only uses samples of
    the same domain (no interpolation across a geological contact)."""
    if not (power > 0 and radius > 0):
        raise ValueError("IDW power and search radius must be positive.")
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
        for i, (v, c) in zip(idxs, res):
            values[i] = v
            counts[i] = c
    model.attributes[field] = values
    model.attributes[field + "_n"] = counts
    if progress:
        progress(1.0)
    return sum(1 for v in values if v is not None)


def _weights_value(d2_list, vals, power):
    nearest = min(range(len(d2_list)), key=d2_list.__getitem__)
    if d2_list[nearest] < 1e-18:
        return vals[nearest]
    half = power / 2.0
    sw = swz = 0.0
    for d2, v in zip(d2_list, vals):
        w = 1.0 / (d2 ** half)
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
        w = np.where(ok, 1.0 / safe ** (power / 2.0), 0.0)
        sw = w.sum(axis=1)
        est = (w * np.where(ok, vk, 0.0)).sum(axis=1) / np.where(sw > 0, sw, 1.0)
        masked = np.where(ok, d2k, np.inf)
        jmin = masked.argmin(axis=1)
        idx = np.arange(len(rows))
        est = np.where(masked[idx, jmin] < 1e-18, vk[idx, jmin], est)    # centre coincides with a sample
        for q, e_, c_ in zip(rows_list, est.tolist(), cnt.tolist()):
            cnt_all[q] = c_
            if c_ >= min_n:
                est_all[q] = e_
    return list(zip(est_all, cnt_all))
