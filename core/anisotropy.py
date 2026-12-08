"""Search ellipsoid (geometric anisotropy) for grade estimation. Pure Python.

The ellipsoid is described like an ore body: the plane of the vein / lens has a strike azimuth and a dip; the major
axis lies in that plane at an angle `pitch` from the strike (0 = along strike, 90 = down dip); the intermediate axis
is the other direction in the plane; the minor axis is the plane normal. `ratio_int` and `ratio_minor` are the
intermediate and minor ranges divided by the major range (1 = no stretching).

Distances are measured after `transform`: coordinates are rotated into the ellipsoid frame and divided by the ratios,
so an anisotropic search becomes an ordinary isotropic one (sphere of radius = major range)."""
import math


class Ellipsoid:
    """Immutable search ellipsoid; the major range itself is the search radius of the estimator."""

    def __init__(self, azimuth=0.0, dip=0.0, pitch=0.0, ratio_int=1.0, ratio_minor=1.0):
        for name, value in (("azimuth", azimuth), ("dip", dip), ("pitch", pitch)):
            if not math.isfinite(value):
                raise ValueError("Ellipsoid %s must be a finite number." % name)
        if not (0.0 <= dip <= 90.0):
            raise ValueError("Ellipsoid dip must be between 0 and 90 degrees.")
        for name, value in (("intermediate", ratio_int), ("minor", ratio_minor)):
            if not (math.isfinite(value) and 0.01 <= value <= 100.0):
                raise ValueError("Ellipsoid %s ratio must be between 0.01 and 100." % name)
        self.azimuth, self.dip, self.pitch = float(azimuth), float(dip), float(pitch)
        self.ratio_int, self.ratio_minor = float(ratio_int), float(ratio_minor)
        a, d, p = (math.radians(self.azimuth), math.radians(self.dip), math.radians(self.pitch))
        strike = (math.sin(a), math.cos(a), 0.0)                      # horizontal, clockwise from north
        # down-dip direction: perpendicular to the strike (to the right of it), tilted down by the dip
        dd = (math.cos(a) * math.cos(d), -math.sin(a) * math.cos(d), -math.sin(d))
        normal = (strike[1] * dd[2] - strike[2] * dd[1], strike[2] * dd[0] - strike[0] * dd[2],
                  strike[0] * dd[1] - strike[1] * dd[0])
        cp, sp = math.cos(p), math.sin(p)
        self.major = tuple(strike[i] * cp + dd[i] * sp for i in range(3))
        self.inter = tuple(-strike[i] * sp + dd[i] * cp for i in range(3))
        self.minor = normal

    @property
    def is_isotropic(self):
        return abs(self.ratio_int - 1.0) < 1e-12 and abs(self.ratio_minor - 1.0) < 1e-12

    def transform(self, points):
        """[(x, y, z)] -> [(u, v, w)] where the search ellipsoid becomes a sphere of the major range."""
        m, n, k = self.major, self.inter, self.minor
        ri, rm = 1.0 / self.ratio_int, 1.0 / self.ratio_minor
        return [((x * m[0] + y * m[1] + z * m[2]),
                 (x * n[0] + y * n[1] + z * n[2]) * ri,
                 (x * k[0] + y * k[1] + z * k[2]) * rm) for x, y, z in points]
