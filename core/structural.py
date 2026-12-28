"""Structural measurements (bedding orientation) from oriented core and surface outcrops.

Angles in degrees. The dip is 0 (horizontal) to 90 (vertical). The azimuth is either the dip direction, or the strike
in the right-hand rule (the dip direction is then strike + 90). Azimuths are clockwise from grid north (+Y) after the
declination has been added. X = east, Y = north, Z = up. Overturned beds need no flag: only the orientation of the
plane is used, the younger side follows from the logged units. Pure Python.
"""
import math
from dataclasses import dataclass

from .util import to_float

DIP_DIRECTION, STRIKE_RHR = "dipdir", "strike"
CONVENTIONS = (DIP_DIRECTION, STRIKE_RHR)
MAX_MODEL = 600                  # each measurement adds two conditions to the RBF
DEPTH_TOLERANCE = 0.5           # a core measurement this far below the end of the hole is still accepted


@dataclass(frozen=True)
class Measurement:
    x: float
    y: float
    z: float
    dip: float
    dipdir: float
    source: str = ""            # hole id of a core measurement, '' for an outcrop

    @property
    def point(self):
        return (self.x, self.y, self.z)


def orientation(azimuth, dip, convention=DIP_DIRECTION, declination=0.0):
    """(dip, dip direction 0..360) from the raw values, or None when they are missing or out of range."""
    if convention not in CONVENTIONS:
        raise ValueError("Unknown angle convention: %r" % (convention,))
    azimuth, dip = to_float(azimuth), to_float(dip)
    if azimuth is None or dip is None or not (0.0 <= dip <= 90.0) or not (-360.0 <= azimuth <= 360.0):
        return None
    turn = 90.0 if convention == STRIKE_RHR else 0.0
    return dip, (azimuth + turn + declination) % 360.0


def normal(dip, dipdir):
    """Upward unit normal of the plane."""
    a, b = math.radians(dipdir), math.radians(dip)
    return (math.sin(a) * math.sin(b), math.cos(a) * math.sin(b), math.cos(b))


def tangents(dip, dipdir):
    """Two orthogonal unit vectors of the plane: along the strike and down the dip."""
    a, b = math.radians(dipdir), math.radians(dip)
    return ((-math.cos(a), math.sin(a), 0.0),
            (math.sin(a) * math.cos(b), math.cos(a) * math.cos(b), -math.sin(b)))


def from_core(rows, trajectories, convention=DIP_DIRECTION, declination=0.0):
    """rows: [(hole id, depth, azimuth, dip)] -> (measurements, {reason: number of skipped rows}).

    Reasons: 'hole' (not among the desurveyed holes), 'depth' (missing, negative or below the hole), 'angle'."""
    out, skipped = [], {}

    def skip(reason):
        skipped[reason] = skipped.get(reason, 0) + 1

    for hole, depth, azimuth, dip in rows:
        trajectory = trajectories.get(str(hole).strip()) if hole is not None else None
        depth = to_float(depth)
        angles = orientation(azimuth, dip, convention, declination)
        if trajectory is None:
            skip("hole")
        elif depth is None or depth < 0 or depth > trajectory.depths[-1] + DEPTH_TOLERANCE:
            skip("depth")
        elif angles is None:
            skip("angle")
        else:
            x, y, z = trajectory.position_at(depth)
            out.append(Measurement(x, y, z, *angles, source=str(hole).strip()))
    return out, skipped


def from_outcrops(rows, convention=DIP_DIRECTION, declination=0.0, height_fn=None):
    """rows: [(x, y, z, azimuth, dip)] -> (measurements, skipped). A missing elevation is taken from height_fn(x, y)
    (the topography). Reasons: 'position', 'angle'."""
    out, skipped = [], {}

    def skip(reason):
        skipped[reason] = skipped.get(reason, 0) + 1

    for x, y, z, azimuth, dip in rows:
        x, y, z = to_float(x), to_float(y), to_float(z)
        if z is None and height_fn is not None and x is not None and y is not None:
            z = to_float(height_fn(x, y))
        angles = orientation(azimuth, dip, convention, declination)
        if x is None or y is None or z is None:
            skip("position")
        elif angles is None:
            skip("angle")
        else:
            out.append(Measurement(x, y, z, *angles))
    return out, skipped


def disc(measurement, radius, sides=12):
    """(vertices, triangles) of a flat disc lying in the measured plane (for the 3D view)."""
    s, d = tangents(measurement.dip, measurement.dipdir)
    c = measurement.point
    verts = [c]
    for i in range(sides):
        a = 2.0 * math.pi * i / sides
        verts.append(tuple(c[k] + radius * (math.cos(a) * s[k] + math.sin(a) * d[k]) for k in range(3)))
    return verts, [(0, 1 + i, 1 + (i + 1) % sides) for i in range(sides)]


def select(measurements, bounds, limit, margin=0.25):
    """(measurements used by a model of this extent, number outside it, number thinned away).

    Measurements farther than margin x size from the data are left out; above `limit` an even subset is taken."""
    size = max(bounds[1] - bounds[0], bounds[3] - bounds[2], bounds[5] - bounds[4], 1e-9) * margin
    inside = [m for m in measurements
              if all(bounds[2 * a] - size <= m.point[a] <= bounds[2 * a + 1] + size for a in range(3))]
    outside = len(measurements) - len(inside)
    if len(inside) <= limit:
        return inside, outside, 0
    step = len(inside) / float(limit)
    return [inside[int(i * step)] for i in range(limit)], outside, len(inside) - limit
