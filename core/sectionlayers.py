"""Geometry of a 2D section for GIS layers (WKT features). Pure Python.

The unfolded section lives in (u, z) coordinates; for the QGIS map it is placed at an origin (ox, oy) with a vertical
exaggeration: X = ox + u, Y = oy + (z - z_bottom) * vexag. Plan layers (the trace, the crossings) keep the real
coordinates."""
import math

from . import accel


def _hexcolor(rgb):
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(c))) for c in rgb)


def _fmt(v):
    return "%.6f" % v


def _ring(points):
    pts = list(points)
    if pts[0] != pts[-1]:
        pts.append(pts[0])
    return "(" + ", ".join("%s %s" % (_fmt(x), _fmt(y)) for x, y in pts) + ")"


def wkt_point(x, y):
    return "POINT (%s %s)" % (_fmt(x), _fmt(y))


def wkt_linestring(points):
    return "LINESTRING (" + ", ".join("%s %s" % (_fmt(x), _fmt(y)) for x, y in points) + ")"


def wkt_polygon(exterior, holes=()):
    return "POLYGON (" + ", ".join(_ring(r) for r in [exterior] + list(holes)) + ")"


def _area(poly):
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(poly, poly[1:] + poly[:1], strict=False)) / 2.0


def _inside(point, poly):
    x, y = point
    hit = False
    for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1], strict=False):
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            hit = not hit
    return hit


def group_rings(loops):
    """Loops (closed polygons) -> [(exterior, [holes])] by nesting: a loop inside an odd number of others is a hole
    of the smallest loop around it (the even-odd rule used when the section is drawn)."""
    loops = [ring for ring in loops if len(ring) >= 3 and abs(_area(ring)) > 0]
    order = sorted(range(len(loops)), key=lambda i: -abs(_area(loops[i])))
    depth, parent = {}, {}
    for pos, i in enumerate(order):
        containers = [j for j in order[:pos] if _inside(loops[i][0], loops[j])]
        depth[i] = len(containers)
        parent[i] = containers[-1] if containers else None        # the smallest one (order is by area, descending)
    out = []
    for i in order:
        if depth[i] % 2 == 0:
            out.append((loops[i], [loops[j] for j in order if depth[j] % 2 == 1 and parent[j] == i]))
    return out


def _repair(exterior, holes):
    """[(exterior, holes)] of one body polygon; an invalid one (touching or self-crossing outline) is repaired with
    Shapely. Without Shapely, or when the repair fails, the polygon is kept as it is."""
    shapely = accel.shapely_or_none()
    if shapely is None:
        return [(exterior, holes)]
    try:
        polygon = shapely.Polygon(exterior, holes)
        if polygon.is_valid:
            return [(exterior, holes)]
        parts, stack = [], [shapely.make_valid(polygon)]
        while stack:
            geom = stack.pop(0)
            if geom.geom_type == "Polygon" and geom.area > 0:
                parts.append((list(geom.exterior.coords), [list(r.coords) for r in geom.interiors]))
            else:
                stack.extend(getattr(geom, "geoms", ()))          # lines and points of the repair are dropped
        return parts or [(exterior, holes)]
    except Exception as exc:  # noqa: BLE001 - fallback: the polygon as it is
        accel.note_fallback("section layers", exc, "Shapely")
        return [(exterior, holes)]


def profile_layers(section, profile, bodies, ties, bends, vexag=1.0, origin=(0.0, 0.0), blocks=()):
    """Features of the unfolded section for a GIS (all geometry as WKT).

    profile: [(u0, z0, u1, z1, rgb)] drillhole pieces; bodies: [(name, rgb, fills, lines)]; ties: [(u, label)];
    blocks: [(u0, z0, u1, z1, rgb)]. Returns {'polygons': [(wkt, attrs)], 'lines': [(wkt, attrs)]} where attrs is a
    dict with 'name', 'kind' and 'color' (#rrggbb)."""
    if not (math.isfinite(vexag) and vexag > 0):
        raise ValueError("The vertical exaggeration must be positive.")
    ox, oy = origin
    zb = section.zbottom

    def xy(u, z):
        return ox + u, oy + (z - zb) * vexag

    polygons, lines = [], []
    top = [xy(u, zt) for u, _x, _y, zt in section.samples]
    frame = top + [xy(section.samples[-1][0], zb), xy(0.0, zb)]
    polygons.append((wkt_polygon(frame), {"name": section.name, "kind": "section", "color": _hexcolor(section.color)}))
    for block in blocks:
        if len(block) == 2:                              # outline [(u, z)] of a block of a rotated grid
            outline, rgb = block
        else:
            u0, z0, u1, z1, rgb = block
            outline = [(u0, z0), (u1, z0), (u1, z1), (u0, z1)]
        if len(outline) >= 3:
            polygons.append((wkt_polygon([xy(*p) for p in outline]),
                             {"name": "block", "kind": "block", "color": _hexcolor(rgb)}))
    for name, rgb, fills, _lines in bodies:
        for exterior, holes in (part for ring in group_rings(fills) for part in _repair(*ring)):
            polygons.append((wkt_polygon([xy(*p) for p in exterior], [[xy(*p) for p in h] for h in holes]),
                             {"name": name, "kind": "body", "color": _hexcolor(rgb)}))
    lines.append((wkt_linestring(top), {"name": "topography", "kind": "topography", "color": "#000000"}))
    for u0, z0, u1, z1, rgb in profile:
        lines.append((wkt_linestring([xy(u0, z0), xy(u1, z1)]), {"name": "drillhole", "kind": "drillhole",
                                                                 "color": _hexcolor(rgb)}))
    ztop = max(p[3] for p in section.samples)
    for u in bends:
        lines.append((wkt_linestring([xy(u, zb), xy(u, ztop)]), {"name": "bend", "kind": "bend", "color": "#808080"}))
    for u, label in ties:
        lines.append((wkt_linestring([xy(u, zb), xy(u, ztop)]), {"name": label, "kind": "tie", "color": "#c800c8"}))
    return {"polygons": polygons, "lines": lines}


def plan_layers(section, crossings):
    """Plan view features in the real coordinates: the trace as a line and the crossings as points.

    crossings: [(x, y, label)]. Returns {'line': (wkt, attrs), 'points': [(wkt, attrs)]}."""
    line = (wkt_linestring([(p[0], p[1]) for p in section.trace]),
            {"name": section.name, "kind": "trace", "color": _hexcolor(section.color), "length": section.length})
    points = [(wkt_point(x, y), {"name": label, "kind": "crossing", "color": "#c800c8", "length": 0.0})
              for x, y, label in crossings]
    return {"line": line, "points": points}
