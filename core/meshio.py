"""Readers for mesh files used for wireframe import: DXF (see dxf.py), OBJ, STL (ASCII + binary) and PLY
(ASCII + binary). Pure Python; file size and element counts are validated before anything is allocated."""
import math
import os
import struct

from .dxf import MAX_DXF_BYTES, DxfResult, read_dxf
from .util import Cancelled

MAX_MESH_BYTES = MAX_DXF_BYTES
MAX_TRIANGLES = 6_000_000
SUPPORTED_EXTENSIONS = (".dxf", ".obj", ".stl", ".ply")


def read_mesh(path, progress=None, cancelled=None):
    """Reads a wireframe file by extension and returns a DxfResult (vertices, triangles, polylines, warnings)."""
    ext = os.path.splitext(path)[1].lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValueError("Unsupported wireframe format %r. Supported: %s." % (ext, ", ".join(SUPPORTED_EXTENSIONS)))
    if ext == ".dxf":
        return read_dxf(path, progress, cancelled)
    if os.path.getsize(path) > MAX_MESH_BYTES:
        raise ValueError("The file is larger than %d MB - import refused." % (MAX_MESH_BYTES // 1024 // 1024))
    reader = {".obj": _read_obj, ".stl": _read_stl, ".ply": _read_ply}[ext]
    res = reader(path, progress, cancelled)
    if not res.triangles and not res.polylines:
        res.warnings.append("No geometry found in the file.")
    return res


def _finite(p):
    return math.isfinite(p[0]) and math.isfinite(p[1]) and math.isfinite(p[2])


def _add_triangle(res, a, b, c):
    if len(res.triangles) >= MAX_TRIANGLES:
        raise ValueError("The mesh has more than %s triangles - import refused." % format(MAX_TRIANGLES, ","))
    res.triangles.append((a, b, c))


class _Dedup:
    """Vertex welding (rounded to 1e-6) for formats that store every triangle with its own vertices."""

    def __init__(self, res):
        self.res = res
        self.index = {}

    def __call__(self, p):
        key = (round(p[0], 6), round(p[1], 6), round(p[2], 6))
        i = self.index.get(key)
        if i is None:
            i = len(self.res.vertices)
            self.res.vertices.append(p)
            self.index[key] = i
        return i


# ---------------------------------------------------------------- OBJ
def _read_obj(path, _progress, cancelled):
    res = DxfResult()
    bad = 0
    bad_vertices = set()            # 1-based indices of vertices that could not be parsed
    with open(path, encoding="utf-8", errors="replace") as fh:
        for n, line in enumerate(fh):
            if cancelled and n % 20000 == 0 and cancelled():
                raise Cancelled()
            parts = line.split()
            if not parts:
                continue
            tag = parts[0]
            if tag == "v" and len(parts) >= 4:
                try:
                    p = (float(parts[1]), float(parts[2]), float(parts[3]))
                except ValueError:
                    p = None
                if p is None or not _finite(p):
                    res.vertices.append((0.0, 0.0, 0.0))       # placeholder keeps the indices aligned
                    bad_vertices.add(len(res.vertices))
                    bad += 1
                else:
                    res.vertices.append(p)
            elif tag in ("f", "l") and len(parts) >= 3:
                idx = []
                for tok in parts[1:]:
                    try:
                        i = int(tok.split("/")[0])
                    except ValueError:
                        idx = None
                        break
                    i = len(res.vertices) + i + 1 if i < 0 else i
                    if not 1 <= i <= len(res.vertices) or i in bad_vertices:
                        idx = None
                        break
                    idx.append(i - 1)
                if idx is None:
                    bad += 1
                elif tag == "f":
                    for k in range(1, len(idx) - 1):
                        _add_triangle(res, idx[0], idx[k], idx[k + 1])
                else:
                    res.polylines.append([res.vertices[i] for i in idx])
    if bad:
        res.warnings.append("%d invalid OBJ vertices / faces were skipped." % bad)
    return res


# ---------------------------------------------------------------- STL
def _read_bounded(path, limit=None):
    """The whole file as bytes, refused when it is larger than the limit (no size check the file could outgrow)."""
    limit = MAX_MESH_BYTES if limit is None else limit
    with open(path, "rb") as fh:
        data = fh.read(limit + 1)
    if len(data) > limit:
        raise ValueError("The file is larger than %d MB - import refused." % (limit // 1024 // 1024))
    return data


def _read_stl(path, _progress, cancelled):
    res = DxfResult()
    data = _read_bounded(path)
    weld = _Dedup(res)
    binary = False
    if len(data) >= 84:
        n = struct.unpack_from("<I", data, 80)[0]
        binary = 84 + 50 * n == len(data)               # the header count must match the file size exactly
    if binary:
        for k, rec in enumerate(struct.iter_unpack("<12fH", memoryview(data)[84:])):
            if cancelled and k % 50000 == 0 and cancelled():
                raise Cancelled()
            pts = [rec[3:6], rec[6:9], rec[9:12]]
            if all(_finite(p) for p in pts):
                _add_triangle(res, *(weld(p) for p in pts))
    else:
        text = data.decode("utf-8", errors="replace")
        pts = []
        for k, line in enumerate(text.splitlines()):
            if cancelled and k % 50000 == 0 and cancelled():
                raise Cancelled()
            s = line.split()
            if len(s) == 4 and s[0].lower() == "vertex":
                try:
                    pts.append((float(s[1]), float(s[2]), float(s[3])))
                except ValueError:
                    pts.append((float("nan"),) * 3)
                if len(pts) == 3:
                    if all(_finite(p) for p in pts):
                        _add_triangle(res, *(weld(p) for p in pts))
                    pts = []
    return res


# ---------------------------------------------------------------- PLY
_PLY_TYPES = {"char": "b", "int8": "b", "uchar": "B", "uint8": "B", "short": "h", "int16": "h", "ushort": "H",
              "uint16": "H", "int": "i", "int32": "i", "uint": "I", "uint32": "I", "float": "f", "float32": "f",
              "double": "d", "float64": "d"}


def _ply_header(data):
    end = data.find(b"end_header")
    if end < 0 or end > 65536:
        raise ValueError("Invalid PLY file: no end_header.")
    nl = data.find(b"\n", end)
    if nl < 0:
        raise ValueError("Invalid PLY file: truncated header.")
    lines = data[:nl].decode("ascii", errors="replace").splitlines()
    if not lines or lines[0].strip() != "ply":
        raise ValueError("Invalid PLY file: missing 'ply' magic.")
    fmt, elements = None, []
    for ln in lines[1:]:
        s = ln.split()
        if not s:
            continue
        if s[0] == "format" and len(s) >= 2:
            fmt = s[1]
        elif s[0] == "element" and len(s) == 3:
            try:
                elements.append([s[1], int(s[2]), []])
            except ValueError as exc:
                raise ValueError("Invalid PLY element count.") from exc
        elif s[0] == "property" and elements:
            if s[1] == "list" and len(s) == 5:
                elements[-1][2].append((s[4], s[3], s[2]))      # (name, item type, count type)
            elif len(s) == 3:
                elements[-1][2].append((s[2], s[1], None))
    if fmt not in ("ascii", "binary_little_endian", "binary_big_endian"):
        raise ValueError("Unsupported PLY format %r." % (fmt,))
    return fmt, elements, nl + 1


def _read_ply(path, _progress, cancelled):
    res = DxfResult()
    data = _read_bounded(path)
    fmt, elements, pos = _ply_header(data)
    total = sum(e[1] for e in elements)
    if total > len(data):                               # every element needs at least one byte
        raise ValueError("Invalid PLY file: element counts exceed the file size.")
    if fmt == "ascii":
        _ply_ascii(res, data[pos:].decode("utf-8", errors="replace").split("\n"), elements, cancelled)
    else:
        _ply_binary(res, data, pos, elements, "<" if fmt == "binary_little_endian" else ">", cancelled)
    return res


def _ply_face(res, idx, nverts, bad_vertices):
    if any(not 0 <= i < nverts or i in bad_vertices for i in idx):
        return False
    for k in range(1, len(idx) - 1):
        _add_triangle(res, idx[0], idx[k], idx[k + 1])
    return True


def _ply_ascii(res, lines, elements, cancelled):
    ln = 0
    bad = 0
    bad_vertices = set()            # 0-based indices of vertices that could not be parsed
    for name, count, props in elements:
        names = [p[0] for p in props]
        for k in range(count):
            if cancelled and k % 20000 == 0 and cancelled():
                raise Cancelled()
            if ln >= len(lines):
                raise ValueError("Invalid PLY file: unexpected end of data.")
            tok = lines[ln].split()
            ln += 1
            if name == "vertex":
                try:
                    p = (float(tok[names.index("x")]), float(tok[names.index("y")]), float(tok[names.index("z")]))
                except (ValueError, IndexError):
                    p = (float("nan"),) * 3
                if not _finite(p):
                    bad_vertices.add(len(res.vertices))         # placeholder keeps the indices aligned
                    bad += 1
                    p = (0.0, 0.0, 0.0)
                res.vertices.append(p)
            elif name == "face" and tok:
                try:
                    n = int(tok[0])
                    idx = [int(t) for t in tok[1:1 + n]]
                except ValueError:
                    idx = []
                if len(idx) < 3 or not _ply_face(res, idx, len(res.vertices), bad_vertices):
                    bad += 1
    if bad:
        res.warnings.append("%d invalid PLY vertices / faces were skipped." % bad)


def _ply_binary(res, data, pos, elements, endian, cancelled):
    bad = 0
    bad_vertices = set()
    for name, count, props in elements:
        for _name, typ, ctyp in props:
            if typ not in _PLY_TYPES or (ctyp is not None and ctyp not in _PLY_TYPES):
                raise ValueError("Unsupported PLY property type %r." % (typ,))
        scalar = all(p[2] is None for p in props)
        if scalar:
            fmt = endian + "".join(_PLY_TYPES[p[1]] for p in props)
            size = struct.calcsize(fmt)
            if size * count > len(data) - pos:
                raise ValueError("Invalid PLY file: element data exceeds the file size.")
            if name == "vertex":
                names = [p[0] for p in props]
                try:
                    ix, iy, iz = names.index("x"), names.index("y"), names.index("z")
                except ValueError as exc:
                    raise ValueError("PLY vertices have no x, y, z properties.") from exc
                for k, rec in enumerate(struct.iter_unpack(fmt, memoryview(data)[pos:pos + size * count])):
                    if cancelled and k % 50000 == 0 and cancelled():
                        raise Cancelled()
                    p = (float(rec[ix]), float(rec[iy]), float(rec[iz]))
                    if not _finite(p):
                        bad_vertices.add(len(res.vertices))
                        bad += 1
                        p = (0.0, 0.0, 0.0)
                    res.vertices.append(p)
            pos += size * count
        elif name == "face":
            for k in range(count):
                if cancelled and k % 20000 == 0 and cancelled():
                    raise Cancelled()
                idx = None
                for _pname, typ, ctyp in props:
                    if ctyp is None:                    # scalar property of a face: skip it
                        pos += struct.calcsize(endian + _PLY_TYPES[typ])
                        continue
                    csize = struct.calcsize(endian + _PLY_TYPES[ctyp])
                    if pos + csize > len(data):
                        raise ValueError("Invalid PLY file: unexpected end of data.")
                    n = struct.unpack_from(endian + _PLY_TYPES[ctyp], data, pos)[0]
                    pos += csize
                    isize = struct.calcsize(endian + _PLY_TYPES[typ])
                    if n < 0 or pos + n * isize > len(data):
                        raise ValueError("Invalid PLY file: face data exceeds the file size.")
                    vals = struct.unpack_from(endian + _PLY_TYPES[typ] * n, data, pos)
                    pos += n * isize
                    if _pname in ("vertex_indices", "vertex_index"):
                        idx = list(vals)
                if idx is None or len(idx) < 3 or not _ply_face(res, idx, len(res.vertices), bad_vertices):
                    bad += 1
        else:
            raise ValueError("Unsupported PLY element %r with list properties." % name)
    if bad:
        res.warnings.append("%d invalid PLY vertices / faces were skipped." % bad)
