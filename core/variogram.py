"""Variogram model, experimental variogram and a simple model suggestion. Pure Python (NumPy optional).

Model: gamma(h) = nugget + sill * S(h / range) with S the spherical, exponential or Gaussian structure function.
Covariance for kriging: C(0) = nugget + sill, C(h) = sill * (1 - S(h / range))."""
import math

from . import accel
from .util import Cancelled

KINDS = ("spherical", "exponential", "gaussian")
MAX_PAIR_SAMPLES = 3000          # the experimental variogram uses at most this many samples (pairs grow with n^2)


class Variogram:
    """Isotropic (after the ellipsoid transform) variogram model with a nugget effect."""

    def __init__(self, kind="spherical", nugget=0.0, sill=1.0, range_=100.0):
        if kind not in KINDS:
            raise ValueError("Unknown variogram model: %r (allowed: %s)" % (kind, ", ".join(KINDS)))
        if not all(math.isfinite(x) for x in (nugget, sill, range_)):
            raise ValueError("Variogram parameters must be finite numbers.")
        if nugget < 0 or sill < 0 or nugget + sill <= 0:
            raise ValueError("Variogram: nugget and sill must not be negative and their sum must be positive.")
        if range_ <= 0:
            raise ValueError("Variogram range must be positive.")
        self.kind, self.nugget, self.sill, self.range = kind, float(nugget), float(sill), float(range_)

    def structure(self, h):
        """S(h / range): 0 at h = 0, 1 at and beyond the range (practical range for exponential / Gaussian)."""
        r = h / self.range
        if self.kind == "spherical":
            return 1.0 if r >= 1.0 else 1.5 * r - 0.5 * r ** 3
        if self.kind == "exponential":
            return 1.0 - math.exp(-3.0 * r)
        return 1.0 - math.exp(-3.0 * r * r)

    def gamma(self, h):
        return 0.0 if h <= 0 else self.nugget + self.sill * self.structure(h)

    def cov(self, h):
        """Covariance between two different samples at distance h (h = 0 gives the total variance)."""
        if h <= 1e-12:
            return self.nugget + self.sill
        return self.sill * (1.0 - self.structure(h))

    @property
    def total(self):
        return self.nugget + self.sill


def experimental_variogram(points, values, lag, nlags, tolerance=None, cancelled=None):
    """Omnidirectional semivariogram: [(mean distance, gamma, pairs)] for lags with at least one pair.

    points [(x, y, z)], values [float]. lag = lag width, nlags = number of lags, tolerance = half width of a lag class
    (default lag / 2, i.e. classes touch). With more than MAX_PAIR_SAMPLES samples an even subset is used."""
    if not (lag > 0 and math.isfinite(lag)):
        raise ValueError("Variogram lag must be positive.")
    if nlags < 1 or nlags > 200:
        raise ValueError("Number of lags must be between 1 and 200.")
    if len(points) != len(values):
        raise ValueError("Variogram: points and values differ in length.")
    n = len(points)
    if n < 2:
        raise ValueError("The variogram needs at least 2 samples.")
    if n > MAX_PAIR_SAMPLES:
        step = n / float(MAX_PAIR_SAMPLES)
        idx = [int(i * step) for i in range(MAX_PAIR_SAMPLES)]
        points = [points[i] for i in idx]
        values = [values[i] for i in idx]
        n = len(points)
    tol = lag / 2.0 if tolerance is None else tolerance
    if not (math.isfinite(tol) and 0 < tol <= lag):
        raise ValueError("The lag tolerance must be between 0 and the lag.")
    hmax = lag * nlags + tol
    sums = [0.0] * nlags
    dsum = [0.0] * nlags
    cnt = [0] * nlags
    np = accel.np_or_none()
    done = False
    if np is not None:
        try:
            P = np.asarray(points, dtype=float)
            V = np.asarray(values, dtype=float)
            for i in range(n - 1):
                if cancelled and i % 100 == 0 and cancelled():
                    raise Cancelled()
                d = np.sqrt(((P[i + 1:] - P[i]) ** 2).sum(axis=1))
                g = 0.5 * (V[i + 1:] - V[i]) ** 2
                k = np.floor(d / lag + 0.5).astype(int) - 1       # class k covers lag*(k+1) +- lag/2
                ok = (k >= 0) & (k < nlags) & (np.abs(d - lag * (k + 1)) <= tol) & (d <= hmax)
                for kk in np.unique(k[ok]):
                    m = ok & (k == kk)
                    cnt[kk] += int(m.sum())
                    sums[kk] += float(g[m].sum())
                    dsum[kk] += float(d[m].sum())
            done = True
        except Cancelled:
            raise
        except Exception as exc:  # noqa: BLE001 - fallback: pure Python
            accel.note_fallback("variogram", exc)
            sums, dsum, cnt = [0.0] * nlags, [0.0] * nlags, [0] * nlags
    if not done:
        for i in range(n - 1):
            if cancelled and i % 100 == 0 and cancelled():
                raise Cancelled()
            xi, yi, zi = points[i]
            vi = values[i]
            for j in range(i + 1, n):
                xj, yj, zj = points[j]
                d = math.sqrt((xj - xi) ** 2 + (yj - yi) ** 2 + (zj - zi) ** 2)
                if d > hmax:
                    continue
                k = int(math.floor(d / lag + 0.5)) - 1
                if 0 <= k < nlags and abs(d - lag * (k + 1)) <= tol:
                    cnt[k] += 1
                    sums[k] += 0.5 * (values[j] - vi) ** 2
                    dsum[k] += d
    return [(dsum[k] / cnt[k], sums[k] / cnt[k], cnt[k]) for k in range(nlags) if cnt[k] > 0]


def suggest_model(experimental, variance, kind="spherical"):
    """A rough starting model: sill = what is left above the nugget, range = first lag reaching ~95 % of the plateau.

    experimental: result of experimental_variogram; variance: variance of the data (plateau). Always check visually."""
    if not experimental:
        raise ValueError("No experimental variogram to fit.")
    plateau = variance if variance > 0 else max(g for _, g, _ in experimental)
    if plateau <= 0:
        raise ValueError("The data have no variance - a variogram makes no sense.")
    first = experimental[0]
    nugget = min(0.5 * first[1], 0.3 * plateau)          # half of the first lag, at most 30 % of the plateau
    rng = experimental[-1][0]
    for h, g, _ in experimental:
        if g >= 0.95 * plateau:
            rng = h
            break
    return Variogram(kind, nugget, max(plateau - nugget, 1e-12), max(rng, 1e-9))
