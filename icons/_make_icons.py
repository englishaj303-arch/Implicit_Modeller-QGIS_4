"""Generátor SVG ikon (napodobenina ikon původního pluginu). Spuštění: python _make_icons.py"""
import math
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

# ---- kruhové odznaky sekcí
icons["topography"] = badge(
    stroke("M6 19 C8 13 14 8 21 9 C26 10 27 16 23 20 C19 24 10 25 6 19 Z")
    + stroke("M10 18 C12 14 16 12 20 13 C23 14 23 17 20 19 C17 21 12 22 10 18 Z")
    + stroke("M14 17 C15 15.5 18 15.5 18 17 C18 18.5 15 19 14 17 Z"))

icons["drillholes"] = badge(
    '<path d="M1.5 16 A14.5 14.5 0 0 0 30.5 16 Z" fill="#141414"/>'
    + stroke("M16 4.5 L18.5 6.8 L13.5 9 L18.5 11.2 L13.5 13.4 L16 15.5", 1.5)
    + '<path d="M16 17 V25" stroke="#fff" stroke-width="2.2" stroke-linecap="round"/>'
    + '<polygon points="11.2,22.2 16,28 20.8,22.2" fill="#fff"/>')

dots = ""
for r, y in enumerate(range(8, 26, 4)):
    for c in range(-2, 3):
        x = 16 + c * 4 + (2 if r % 2 else 0)
        if math.hypot(x - 16, y - 16) <= 10.5:
            dots += '<circle cx="%s" cy="%s" r="1.25" fill="%s"/>' % (x, y, INK)
icons["wireframing"] = badge(dots + stroke("M8 12 H24 M8 16 H24 M8 20 H24 M12 8 V24 M16 8 V24 M20 8 V24", 0.5))


def rhombus(o, fill):
    return ('<polygon points="16,%s 26,%s 16,%s 6,%s" fill="%s" stroke="%s" stroke-width="1.1" stroke-linejoin="round"/>'
            % (6 + o, 11 + o, 16 + o, 11 + o, fill, INK))


icons["geological_models"] = badge(rhombus(11, "#c9c9c9") + rhombus(6, "#8e8e8e") + rhombus(1, INK))

hexa = "16,5 26,10.5 26,21.5 16,27 6,21.5 6,10.5"
icons["block_models"] = badge(
    '<polygon points="%s" fill="none" stroke="%s" stroke-width="1.4" stroke-linejoin="round"/>' % (hexa, INK)
    + stroke("M16 16 V27 M16 16 L6 10.5 M16 16 L26 10.5", 1.2)
    + '<polygon points="16,5 21,7.75 16,10.5 11,7.75" fill="%s"/>' % INK)

bars = ""
for i, h in enumerate((5, 8, 11, 14)):
    bars += '<rect x="%s" y="%s" width="3" height="%s" fill="none" stroke="%s" stroke-width="1.2"/>' % (7.5 + i * 4.5, 25 - h, h, INK)
icons["charts"] = badge(bars + stroke("M7 14 L13 10 L18 12.5 L25 6.5 M21 6.5 H25 V10.5", 1.3))

# ---- ikony lišty (bez kruhu)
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
print("vytvořeno %d ikon" % len(icons))
