"""SVG icon generator (imitates the icons of the original plugin). Run: python _make_icons.py"""
import os

HERE = os.path.dirname(os.path.abspath(__file__))
INK = "#2b2b2b"


def svg(body, view=32):
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" width="%d" height="%d">%s</svg>\n'
            % (view, view, view, view, body))


def badge(glyph):
    return svg('<circle cx="16" cy="16" r="14.5" fill="#f4f4f4" stroke="#6a6a6a" stroke-width="1.6"/>' + glyph)


def stroke(d, w=1.4, fill="none", extra=""):
    return '<path d="%s" fill="%s" stroke="%s" stroke-width="%s" stroke-linejoin="round" stroke-linecap="round" %s/>' % (
        d, fill, INK, w, extra)


icons = {}

# ---- round section badges (modelled on the original plugin icons)
CLIP = '<defs><clipPath id="c"><circle cx="16" cy="16" r="13.6"/></clipPath></defs>'

contours = ""
for d in ("M2 22 C8 19 10 12 16 10 C22 8 26 12 30 9",
          "M2 25 C9 22 12 15 17 13 C23 11 27 15 30 12",
          "M2 28 C10 25 14 18 18 16 C24 14 28 18 30 15",
          "M3 17 C7 15 9 9 15 7 C21 5 25 8 29 5",
          "M5 11 C9 9 11 5 16 3 C20 1.5 25 2.5 29 1",
          "M7 31 C13 28 17 22 20 19 C25 16 28 20 31 18",
          "M12 16 C13 14 17 13 18 15 C19 17 15 19 12 16 Z",
          "M9 21 C11 17 16 15 20 17 C22 19 19 23 14 23 C11 23 8 22 9 21 Z"):
    contours += stroke(d, 1.1)
icons["topography"] = badge(CLIP + '<g clip-path="url(#c)">' + contours + "</g>")

hatch = ""
for y in range(5, 24, 3):
    hatch += '<path d="M13 %d L19 %d" stroke="%s" stroke-width="1.3"/>' % (y + 3, y, INK)
icons["drillholes"] = badge(
    CLIP + '<g clip-path="url(#c)"><rect x="0" y="17.5" width="32" height="15" fill="#141414"/>'
    + '<rect x="13" y="3" width="6" height="22" fill="#fff" stroke="%s" stroke-width="1.2"/>' % INK
    + hatch + "</g>")

mesh = ""
for rx in (4, 8, 12, 13.2):
    mesh += '<ellipse cx="16" cy="16" rx="%s" ry="13.4" fill="none" stroke="%s" stroke-width="0.9"/>' % (rx, INK)
for ry in (3.5, 7.5, 11, 13.2):
    mesh += '<ellipse cx="16" cy="16" rx="13.4" ry="%s" fill="none" stroke="%s" stroke-width="0.9"/>' % (ry, INK)
mesh += '<path d="M16 2.6 V29.4 M2.6 16 H29.4" stroke="%s" stroke-width="0.9"/>' % INK
icons["wireframing"] = badge(mesh)


def slab(cy, fill):
    top = "4,%s 16,%s 28,%s 16,%s" % (cy, cy - 4.2, cy, cy + 4.2)
    side = "4,%s 16,%s 28,%s 28,%s 16,%s 4,%s" % (cy, cy + 4.2, cy, cy + 2, cy + 6.2, cy + 2)
    return ('<polygon points="%s" fill="#d8d8d8" stroke="%s" stroke-width="1" stroke-linejoin="round"/>' % (side, INK)
            + '<polygon points="%s" fill="%s" stroke="%s" stroke-width="1" stroke-linejoin="round"/>' % (top, fill, INK))


icons["geological_models"] = badge(slab(22, "#bdbdbd") + slab(16, "#8a8a8a") + slab(10, INK))


def small_cube(cx, cy, r=5.6):
    k = 0.866 * r
    v = [(cx, cy - r), (cx + k, cy - r / 2), (cx + k, cy + r / 2), (cx, cy + r), (cx - k, cy + r / 2), (cx - k, cy - r / 2)]
    pts = " ".join("%.2f,%.2f" % q for q in v)
    return ('<polygon points="%s" fill="#fff" stroke="%s" stroke-width="1.1" stroke-linejoin="round"/>' % (pts, INK)
            + '<path d="M%.2f %.2f L%.2f %.2f M%.2f %.2f L%.2f %.2f M%.2f %.2f L%.2f %.2f" stroke="%s" stroke-width="0.9"/>' % (
                cx, cy, cx, cy + r, cx, cy, v[5][0], v[5][1], cx, cy, v[1][0], v[1][1], INK))


icons["block_models"] = badge(small_cube(10.7, 20) + small_cube(21.3, 20) + small_cube(16, 11.2))

bars = ""
for i, h in enumerate((5, 8, 11, 14)):
    bars += '<rect x="%s" y="%s" width="3.2" height="%s" fill="#fff" stroke="%s" stroke-width="1.2"/>' % (7 + i * 4.6, 25.5 - h, h, INK)
    bars += '<path d="M%s %s V25.5" stroke="%s" stroke-width="0.6"/>' % (8.6 + i * 4.6, 25.5 - h + 2, INK)
icons["charts"] = badge(bars + stroke("M6.5 15 L13 10.5 L18 13 L25.5 6.5 M21 6.5 H25.5 V11", 1.3)
                        + stroke("M6 26.5 H26", 1.2))

# ---- toolbar icons (no circle)
icons["save"] = svg(
    stroke("M4 4 H24 L28 8 V28 H4 Z", 1.8, "#fff")
    + stroke("M9 4 V12 H22 V4", 1.6) + stroke("M8 28 V18 H24 V28", 1.6) + stroke("M19 6.5 V10", 2))
icons["open"] = svg(
    stroke("M3 9 H12 L15 12 H26 V25 H3 Z", 1.8, "#fff") + stroke("M3 25 L7 15 H29 L25 25", 1.8, "#fff"))
icons["brush"] = svg(
    '<path d="M21 3 L29 11 L26 13 L19 6 Z" fill="%s"/>' % INK
    + '<path d="M19 8 L24 13 L17 18 L14 15 Z" fill="%s"/>' % INK
    + '<path d="M14 16 L17 19 C14 24 9 28 3 28 C4 22 8 17 14 16 Z" fill="%s"/>' % INK
    + '<path d="M9 20 L12 23 M6 24 L8 26" stroke="#fff" stroke-width="1" stroke-linecap="round"/>')

V = {"top": (16, 3), "tr": (27, 9), "br": (27, 22), "bot": (16, 29), "bl": (5, 22), "tl": (5, 9), "c": (16, 16)}


def cube(face):
    faces = {
        "top": ["top", "tr", "c", "tl"],
        "left": ["tl", "c", "bot", "bl"],
        "right": ["tr", "br", "bot", "c"],
        "bottom": ["bl", "bot", "br", "c"],
        None: [],
    }[face]
    fill = ""
    if faces:
        fill = '<polygon points="%s" fill="%s"/>' % (" ".join("%s,%s" % V[k] for k in faces), INK)
    outline = '<polygon points="%s" fill="none" stroke="%s" stroke-width="1.6" stroke-linejoin="round"/>' % (
        " ".join("%s,%s" % V[k] for k in ("top", "tr", "br", "bot", "bl", "tl")), INK)
    inner = '<path d="M16 16 V29 M16 16 L5 9 M16 16 L27 9" stroke="%s" stroke-width="0.7" fill="none"/>' % INK
    return svg(inner + fill + outline)


for name, face in (("view_top", "top"), ("view_bottom", "bottom"), ("view_left", "left"),
                   ("view_right", "right"), ("view_iso", None)):
    icons[name] = cube(face)

for name, content in icons.items():
    with open(os.path.join(HERE, name + ".svg"), "w", encoding="utf-8") as fh:
        fh.write(content)
print("created %d icons" % len(icons))
