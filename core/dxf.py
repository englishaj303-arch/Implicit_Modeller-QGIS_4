"""Minimální čtečka ASCII DXF pro wireframy (3DFACE, POLYFACE/POLYGON MESH,
LINE, 3D POLYLINE, LWPOLYLINE). Bez závislostí."""
import os

from .util import Cancelled


class DxfResult:
    def __init__(self):
        self.vertices = []
        self.triangles = []
        self.polylines = []   # [[(x,y,z), ...]]
        self.counts = {}
        self.warnings = []


MAX_DXF_BYTES = 500 * 1024 * 1024   # ochrana paměti proti obřím / škodlivým souborům


def _pairs(path):
    if os.path.getsize(path) > MAX_DXF_BYTES:
        raise ValueError("DXF soubor je větší než %d MB – import byl odmítnut." % (MAX_DXF_BYTES // 1024 // 1024))
    with open(path, "rb") as fh:
        head = fh.read(22)
        if head.startswith(b"AutoCAD Binary DXF"):
            raise ValueError("Binární DXF není podporováno – uložte soubor jako ASCII DXF.")
        data = head + fh.read()
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("cp1250", errors="replace")   # starší CAD programy; nikdy nevyhodí výjimku
    lines = text.splitlines()
    i, n = 0, len(lines)
    while i < n - 1:
        code = lines[i].strip()
        if code.lstrip("-").isdigit():
            yield int(code), lines[i + 1].strip()
            i += 2
        else:
            i += 1          # prázdný / poškozený řádek na místě kódu: posun o 1, aby se páry znovu zarovnaly


def _entities(path):
    """Vrací seznam entit; entita = list (code, value) začínající (0, TYP)."""
    section = None
    ents, cur = [], None
    expect_name = False
    for code, val in _pairs(path):
        if code == 0 and val == "SECTION":
            expect_name = True
            continue
        if expect_name and code == 2:
            section = val
            expect_name = False
            continue
        if code == 0 and val == "ENDSEC":
            if cur:
                ents.append(cur)
                cur = None
            section = None
            continue
        if section != "ENTITIES":
            continue
        if code == 0:
            if cur:
                ents.append(cur)
            cur = [(0, val)]
        elif cur is not None:
            cur.append((code, val))
    if cur:
        ents.append(cur)
    return ents


def _num(v):
    try:
        return float(v)
    except ValueError:
        return 0.0


def _xyz(ent, base):
    """Vrací bod z kódů base,base+10,base+20 (např. 10,20,30)."""
    out = [0.0, 0.0, 0.0]
    for code, val in ent:
        if code == base:
            out[0] = _num(val)
        elif code == base + 10:
            out[1] = _num(val)
        elif code == base + 20:
            out[2] = _num(val)
    return tuple(out)


def read_dxf(path, progress=None, cancelled=None):
    res = DxfResult()
    ents = _entities(path)
    index = {}

    def vid(p):
        key = (round(p[0], 6), round(p[1], 6), round(p[2], 6))
        i = index.get(key)
        if i is None:
            i = len(res.vertices)
            res.vertices.append(p)
            index[key] = i
        return i

    def count(name):
        res.counts[name] = res.counts.get(name, 0) + 1

    i = 0
    n = len(ents)
    while i < n:
        if cancelled and cancelled():
            raise Cancelled()
        if progress and i % 2000 == 0:
            progress(i / max(1, n))
        e = ents[i]
        typ = e[0][1]
        if typ == "3DFACE":
            pts = [_xyz(e, 10), _xyz(e, 11), _xyz(e, 12)]
            has4 = any(code in (13, 23, 33) for code, _ in e)
            pts.append(_xyz(e, 13) if has4 else pts[2])      # chybí-li 4. vrchol, je roven 3.
            ids = [vid(p) for p in pts]
            if ids[0] != ids[1] and ids[1] != ids[2] and ids[0] != ids[2]:
                res.triangles.append((ids[0], ids[1], ids[2]))
            if ids[3] != ids[2] and ids[3] != ids[0]:
                res.triangles.append((ids[0], ids[2], ids[3]))
            count("3DFACE")
        elif typ == "LINE":
            res.polylines.append([_xyz(e, 10), _xyz(e, 11)])
            count("LINE")
        elif typ == "LWPOLYLINE":
            elev = 0.0
            xs, ys = [], []
            for code, val in e:
                if code == 38:
                    elev = _num(val)
                elif code == 10:
                    xs.append(_num(val))
                elif code == 20:
                    ys.append(_num(val))
            if len(xs) >= 2:
                res.polylines.append([(x, y, elev) for x, y in zip(xs, ys)])
            count("LWPOLYLINE")
        elif typ == "POLYLINE":
            flags = 0
            m = nn = 0
            for code, val in e:
                if code == 70:
                    flags = int(_num(val))
                elif code == 71:
                    m = int(_num(val))
                elif code == 72:
                    nn = int(_num(val))
            verts = []
            j = i + 1
            while j < n and ents[j][0][1] == "VERTEX":
                v = ents[j]
                vf = 0
                idx = []
                for code, val in v:
                    if code == 70:
                        vf = int(_num(val))
                    elif code in (71, 72, 73, 74):
                        idx.append(int(_num(val)))
                verts.append((vf, _xyz(v, 10), idx))
                j += 1
            if flags & 64:  # polyface
                coords = [p for vf, p, _ in verts if vf & 64]
                base = [vid(p) for p in coords]
                for vf, _, idx in verts:
                    if vf & 128 and not vf & 64:
                        face = [abs(k) - 1 for k in idx if k != 0]
                        face = [base[k] for k in face if 0 <= k < len(base)]
                        for a in range(1, len(face) - 1):
                            res.triangles.append((face[0], face[a], face[a + 1]))
                count("POLYFACE")
            elif flags & 16 and m > 1 and nn > 1 and len(verts) < m * nn:
                res.warnings.append("POLYMESH %dx%d má jen %d vrcholů – přeskočeno." % (m, nn, len(verts)))
                count("POLYMESH_BAD")
            elif flags & 16 and m > 1 and nn > 1:  # polygon mesh
                ids = [vid(p) for _, p, _ in verts[:m * nn]]
                mc, nc = bool(flags & 1), bool(flags & 32)
                for a in range(m if mc else m - 1):
                    for b in range(nn if nc else nn - 1):
                        a2, b2 = (a + 1) % m, (b + 1) % nn
                        q = (ids[a * nn + b], ids[a2 * nn + b], ids[a2 * nn + b2], ids[a * nn + b2])
                        res.triangles.append((q[0], q[1], q[2]))
                        res.triangles.append((q[0], q[2], q[3]))
                count("POLYMESH")
            else:
                pts = [p for _, p, _ in verts]
                if len(pts) >= 2:
                    if flags & 1:
                        pts.append(pts[0])
                    res.polylines.append(pts)
                count("POLYLINE")
            i = j  # přeskoč VERTEXy; SEQEND (nebo další entita) se zpracuje v dalším kroku
            continue
        i += 1
    unsupported = {e[0][1] for e in ents} - {"3DFACE", "LINE", "LWPOLYLINE", "POLYLINE", "VERTEX", "SEQEND"}
    if unsupported:
        res.warnings.append("Nepodporované entity přeskočeny: " + ", ".join(sorted(unsupported)))
    if not res.triangles and not res.polylines:
        res.warnings.append("V souboru nebyla nalezena žádná podporovaná geometrie (3DFACE, POLYFACE, POLYLINE, LINE).")
    return res


def write_simple_dxf(path, vertices, triangles):
    """Zápis 3DFACE (používá se v testech a pro ukázková data)."""
    out = ["0", "SECTION", "2", "ENTITIES"]
    for a, b, c in triangles:
        out += ["0", "3DFACE", "8", "0"]
        for base, p in ((10, vertices[a]), (11, vertices[b]), (12, vertices[c]), (13, vertices[c])):
            out += [str(base), repr(p[0]), str(base + 10), repr(p[1]), str(base + 20), repr(p[2])]
    out += ["0", "ENDSEC", "0", "EOF"]
    with open(path, "w", newline="\n", encoding="utf-8") as fh:
        fh.write("\n".join(out) + "\n")
