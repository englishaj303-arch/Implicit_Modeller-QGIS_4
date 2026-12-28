"""Simple software-rendered 3D viewer based on QPainter.

Reason: the plugin must not have external dependencies (no PyVista/VTK/OpenGL).
While rotating, a fast version is drawn with the painter's algorithm (triangles sorted by depth, flat shading).
The full quality image (after the mouse is released, and the exported image) is rendered by the software Z-buffer
of core/zbuffer.py when NumPy is available: exact depth per pixel, so intersecting bodies, boreholes inside
surfaces and sections show correct contacts; translucent surfaces are blended in exact depth order. Without NumPy
(or for a scene that is too large) the painter's algorithm is used for the full image as well.

Interactive X / Y / Z clipping planes cut the triangles (and lines) so that the inside of closed bodies can be
inspected; camera positions can be saved and restored (bookmarks) and the view exported as an image.
"""
import itertools
import math

from qgis.PyQt.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from qgis.PyQt.QtGui import QBrush, QColor, QFont, QImage, QLinearGradient, QPainter, QPen, QPolygonF
from qgis.PyQt.QtWidgets import QWidget

from ..core import accel, viewstate, zbuffer
from ..core.i18n import tr, tr_msg
from ..core.util import fmt_num, ramp_color

FOV = math.radians(40.0)
DEPTH_MODES = ("painter", "zbuffer", "zbuffer2x")           # painter's algorithm, Z-buffer, Z-buffer with 2x2 smoothing
CUT_OUTLINE_COLOR = (230, 50, 50)
MAX_ZBUFFER_PIXELS = 12000000           # image pixels (x4 with smoothing) the Z-buffer is used for


_UIDS = itertools.count(1)       # id() of a deleted object can be reused, these numbers cannot


class SceneObject:
    def __init__(self, name, group, verts=None, tris=None, segs=None, color=(160, 160, 160),
                 opacity=1.0, pickable=False, seg_width=3.0, lod=None, tri_colors=None, smooth=False):
        self.uid = next(_UIDS)
        self.name = name
        self.group = group
        self.verts = verts or []
        self.tris = tris or []
        self.segs = segs or []      # [((x,y,z),(x,y,z),(r,g,b))]
        self.color = color
        self.opacity = opacity
        self.pickable = pickable
        self.seg_width = seg_width
        self.visible = True
        self._normals = None
        self.lod = lod                  # optional coarse mesh (verts, tris) used while rotating
        self.tri_colors = tri_colors    # optional per-triangle colours (block models)
        self._lod_normals = None
        self.smooth = smooth            # smooth (Gouraud) shading in the Z-buffer image: bodies from isosurfaces
        self._np = None                 # cached NumPy arrays for the Z-buffer (see Viewer3D._np_geometry)
        self._drop_invalid_triangles()
        pts = list(self.verts)
        for a, b, _ in self.segs:
            pts.append(a)
            pts.append(b)
        if pts:
            self.bounds = (min(p[0] for p in pts), max(p[0] for p in pts),
                           min(p[1] for p in pts), max(p[1] for p in pts),
                           min(p[2] for p in pts), max(p[2] for p in pts))
        else:
            self.bounds = None

    def _drop_invalid_triangles(self):
        """Triangles that point outside the vertex list (damaged external data) are removed, so drawing and the
        normals cannot raise IndexError. The check itself is a fast min / max over the index lists."""
        n = len(self.verts)
        if not self.tris or (min(map(min, self.tris)) >= 0 and max(map(max, self.tris)) < n):
            return
        keep = [i for i, (a, b, c) in enumerate(self.tris) if 0 <= a < n and 0 <= b < n and 0 <= c < n]
        if self.tri_colors is not None and len(self.tri_colors) == len(self.tris):
            self.tri_colors = [self.tri_colors[i] for i in keep]
        self.tris = [self.tris[i] for i in keep]

    def mesh(self, fast):
        """(verts, tris, normals) to draw: the coarse LOD in fast mode when available."""
        if fast and self.lod is not None:
            if self._lod_normals is None:
                self._lod_normals = self._face_normals(self.lod[0], self.lod[1])
            return self.lod[0], self.lod[1], self._lod_normals
        return self.verts, self.tris, self.normals()

    def normals(self):
        if self._normals is None:
            self._normals = self._face_normals(self.verts, self.tris)
        return self._normals

    @staticmethod
    def _face_normals(v, tris):
        ns = []
        for a, b, c in tris:
            ax, ay, az = v[a]
            ux, uy, uz = v[b][0] - ax, v[b][1] - ay, v[b][2] - az
            wx, wy, wz = v[c][0] - ax, v[c][1] - ay, v[c][2] - az
            nx, ny, nz = uy * wz - uz * wy, uz * wx - ux * wz, ux * wy - uy * wx
            ln = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
            ns.append((nx / ln, ny / ln, nz / ln))
        return ns


class _Basis:
    pass


class Viewer3D(QWidget):
    digitized = pyqtSignal(list)       # [(x,y,z), ...] finished trace
    digitizingCancelled = pyqtSignal()
    statusMessage = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(300, 240)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.objects = []
        self.legend = None
        self.labels = []               # [((x,y,z), text)]
        self.dark = False
        self.fast_max_tris = 12000      # triangles drawn while rotating (set from the Settings tab)
        self.bg = QColor(225, 240, 248)
        self.yaw = math.radians(-60)
        self.pitch = math.radians(25)
        self.dist = 1000.0
        self.target = [0.0, 0.0, 0.0]
        self._last = None
        self._press = None
        self._moved = False
        self._interacting = False
        self._cache = None
        self._digit = None
        self._brush_cache = {}
        self.depth_mode = "zbuffer"
        self.cut_outline = True
        self.clip = [{"enabled": False, "frac": 0.5, "keep_high": True} for _ in range(3)]   # X, Y, Z planes
        self._zfail = None              # last reason why the Z-buffer was not used (shown once)
        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.setInterval(140)
        self._settle.timeout.connect(self._finish_interaction)
        self.setMouseTracking(False)

    # ------------------------------------------------------------ scene
    def add_object(self, obj, fit=False):
        self.objects.append(obj)
        self._invalidate()
        if fit or len(self.objects) == 1:
            self.fit()

    def remove_object(self, obj):
        if obj in self.objects:
            self.objects.remove(obj)
            self._invalidate()

    def remove_group(self, group):
        self.objects = [o for o in self.objects if o.group != group]
        self._invalidate()

    def clear(self):
        self.objects = []
        self.legend = None
        self.labels = []
        self._invalidate()

    def _invalidate(self):
        self._cache = None
        self.update()

    def set_background(self, color):
        self.bg = QColor(color)
        self._invalidate()

    def set_dark(self, dark):
        self.dark = dark
        self._invalidate()

    def scene_bounds(self):
        bs = [o.bounds for o in self.objects if o.visible and o.bounds]
        if not bs:
            return None
        return (min(b[0] for b in bs), max(b[1] for b in bs), min(b[2] for b in bs),
                max(b[3] for b in bs), min(b[4] for b in bs), max(b[5] for b in bs))

    # ------------------------------------------------------------ depth mode, clipping planes, camera bookmarks
    def set_depth_mode(self, mode):
        if mode in DEPTH_MODES and mode != self.depth_mode:
            self.depth_mode = mode
            self._zfail = None
            self._invalidate()

    def set_clip(self, axis, enabled=None, frac=None, keep_high=None):
        """Clipping plane of one axis (0 = X, 1 = Y, 2 = Z): enabled, position as a fraction 0..1 of the scene
        extent, and which side is kept (keep_high: the side with larger coordinates)."""
        c = self.clip[axis]
        if enabled is not None:
            c["enabled"] = bool(enabled)
        if frac is not None and math.isfinite(frac):
            c["frac"] = min(1.0, max(0.0, float(frac)))
        if keep_high is not None:
            c["keep_high"] = bool(keep_high)
        self._invalidate()

    def set_cut_outline(self, on):
        self.cut_outline = bool(on)
        self._invalidate()

    def clip_values(self):
        """World coordinate of every clipping plane (None while the scene is empty)."""
        b = self.scene_bounds()
        if b is None:
            return [None, None, None]
        return [b[2 * a] + self.clip[a]["frac"] * (b[2 * a + 1] - b[2 * a]) for a in range(3)]

    def _clip_planes(self):
        """[(normal, offset, emit_cut)] of the enabled planes; a point p is kept when normal . p - offset >= 0."""
        values = self.clip_values()
        planes = []
        for axis, c in enumerate(self.clip):
            if not c["enabled"] or values[axis] is None:
                continue
            n = [0.0, 0.0, 0.0]
            n[axis] = 1.0 if c["keep_high"] else -1.0
            planes.append((tuple(n), values[axis] if c["keep_high"] else -values[axis], self.cut_outline))
        return planes

    def camera_state(self):
        """Everything that defines the view (camera and clipping planes) as plain JSON-able data."""
        return {"yaw": self.yaw, "pitch": self.pitch, "dist": self.dist, "target": list(self.target),
                "clip": [dict(c) for c in self.clip]}

    def set_camera_state(self, state):
        """Restores camera_state(); raises ValueError for damaged data."""
        st = viewstate.clean_state(state)
        self.yaw, self.pitch, self.dist, self.target = st["yaw"], st["pitch"], st["dist"], st["target"]
        for axis, c in enumerate(st["clip"]):
            self.set_clip(axis, c["enabled"], c["frac"], c["keep_high"])
        self._invalidate()

    def render_image(self, scale=1, transparent=False):
        """The current view as a QImage `scale` times larger than the widget (full quality, with axes and legend)."""
        scale = max(1, min(8, int(scale)))
        img = self._full_render(scale, transparent)
        p = QPainter(img)
        p.scale(scale, scale)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._draw_triad(p, self._basis())
        self._draw_legend(p)
        p.end()
        return img

    # ------------------------------------------------------------ kamera
    def fit(self):
        b = self.scene_bounds()
        if b is None:
            return
        self.target = [(b[0] + b[1]) / 2, (b[2] + b[3]) / 2, (b[4] + b[5]) / 2]
        r = 0.5 * math.sqrt((b[1] - b[0]) ** 2 + (b[3] - b[2]) ** 2 + (b[5] - b[4]) ** 2) or 1.0
        self.dist = r / math.sin(FOV / 2) * 1.05
        self._invalidate()

    def set_view(self, name):
        views = {"top": (-90, 89.9), "bottom": (-90, -89.9), "front": (-90, 0), "back": (90, 0),
                 "left": (180, 0), "right": (0, 0), "iso": (-60, 25)}
        yaw, pitch = views[name]
        self.yaw, self.pitch = math.radians(yaw), math.radians(pitch)
        self.fit()

    def _basis(self):
        B = _Basis()
        cp = math.cos(self.pitch)
        off = (cp * math.cos(self.yaw), cp * math.sin(self.yaw), math.sin(self.pitch))
        B.pos = tuple(self.target[i] + self.dist * off[i] for i in range(3))
        f = tuple(-o for o in off)
        B.fwd = f
        rx, ry = f[1] * 1 - f[2] * 0, f[2] * 0 - f[0] * 1   # fwd × (0,0,1)
        ln = math.sqrt(rx * rx + ry * ry) or 1.0
        B.right = (rx / ln, ry / ln, 0.0)
        r = B.right
        B.up = (r[1] * f[2] - r[2] * f[1], r[2] * f[0] - r[0] * f[2], r[0] * f[1] - r[1] * f[0])
        B.w, B.h = self.width(), self.height()
        B.cx, B.cy = B.w / 2.0, B.h / 2.0
        B.f = 0.5 * B.h / math.tan(FOV / 2)
        B.near = max(self.dist * 0.01, 1e-6)
        return B

    @staticmethod
    def _project(verts, B):
        px, py, pz = B.pos
        rx, ry, rz = B.right
        ux, uy, uz = B.up
        fx, fy, fz = B.fwd
        f, cx, cy, near = B.f, B.cx, B.cy, B.near
        out = []
        ap = out.append
        for x, y, z in verts:
            vx, vy, vz = x - px, y - py, z - pz
            zc = vx * fx + vy * fy + vz * fz
            if zc < near:
                ap(None)
            else:
                ap((cx + f * (vx * rx + vy * ry + vz * rz) / zc,
                    cy - f * (vx * ux + vy * uy + vz * uz) / zc, zc))
        return out

    # ------------------------------------------------------------ drawing
    def _style(self, rgb, level, alpha, width=None, edge=0.6):
        key = (rgb, level, alpha, width, edge)
        v = self._brush_cache.get(key)
        if v is None:
            k = 0.45 + 0.55 * level / 15.0
            c = QColor(min(255, int(rgb[0] * k)), min(255, int(rgb[1] * k)), min(255, int(rgb[2] * k)),
                       int(255 * alpha))
            if width is None:
                v = (QBrush(c), QPen(c, edge))
            else:
                pen = QPen(c, width)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                v = (None, pen)
            if len(self._brush_cache) > 5000:
                self._brush_cache.clear()
            self._brush_cache[key] = v
        return v

    @staticmethod
    def _point_kept(p, planes):
        return all(n[0] * p[0] + n[1] * p[1] + n[2] * p[2] - off >= 0 for n, off, _ in planes)

    def _kept_vertices(self, verts, planes):
        """Per vertex: is it on the kept side of every clipping plane (None when nothing is clipped)."""
        if not planes:
            return None
        return [self._point_kept(v, planes) for v in verts]

    def _render_scene(self, painter, fast):
        B = self._basis()
        items = []
        fwd = B.fwd
        max_tris = self.fast_max_tris if fast else 10 ** 9
        total_tris = sum(len(o.mesh(fast)[1]) for o in self.objects if o.visible)
        stride = max(1, int(math.ceil(total_tris / max_tris))) if total_tris > max_tris else 1
        # when triangles are skipped (stride > 1) the kept ones are outlined with a thick pen of the same colour,
        # so the skipped neighbours do not leave transparent holes while rotating
        edge = min(6.0, 0.6 + 1.2 * (stride - 1)) if stride > 1 else 0.6
        w, h = B.w, B.h
        planes = self._clip_planes()
        for o in self.objects:
            if not o.visible:
                continue
            if o.tris:
                verts, tris, ns = o.mesh(fast)
                tc = o.tri_colors if (o.tri_colors is not None and len(o.tri_colors) == len(tris)) else None
                P = self._project(verts, B)
                kept = self._kept_vertices(verts, planes)
                rgb = tuple(o.color)
                al = o.opacity
                for t in range(0, len(tris), stride):
                    a, b, c = tris[t]
                    pa, pb, pc = P[a], P[b], P[c]
                    if pa is None or pb is None or pc is None:
                        continue
                    if kept is not None and not (kept[a] or kept[b] or kept[c]):
                        continue                    # (approximate: the painter's version drops whole triangles)
                    if ((pa[0] < 0 and pb[0] < 0 and pc[0] < 0) or (pa[0] > w and pb[0] > w and pc[0] > w) or
                            (pa[1] < 0 and pb[1] < 0 and pc[1] < 0) or (pa[1] > h and pb[1] > h and pc[1] > h)):
                        continue
                    n = ns[t]
                    lvl = int(abs(n[0] * fwd[0] + n[1] * fwd[1] + n[2] * fwd[2]) * 15)
                    items.append(((pa[2] + pb[2] + pc[2]) / 3.0, 0, (pa[0], pa[1], pb[0], pb[1], pc[0], pc[1]),
                                  tc[t] if tc is not None else rgb, lvl, al, edge))
            if o.segs:
                flat = []
                for a, b, _ in o.segs:
                    flat.append(a)
                    flat.append(b)
                P = self._project(flat, B)
                wd = o.seg_width
                for s, (_, _, rgb) in enumerate(o.segs):
                    pa, pb = P[2 * s], P[2 * s + 1]
                    if pa is None or pb is None:
                        continue
                    if planes and not (self._point_kept(flat[2 * s], planes) or self._point_kept(flat[2 * s + 1], planes)):
                        continue
                    items.append(((pa[2] + pb[2]) / 2.0, 1, (pa[0], pa[1], pb[0], pb[1]), tuple(rgb), 15, 1.0, wd))
        items.sort(key=lambda it: -it[0])
        for _depth, kind, c, rgb, lvl, al, wd in items:
            if kind == 0:
                br, pen = self._style(rgb, lvl, al, None, wd)
                painter.setBrush(br)
                painter.setPen(pen)
                painter.drawPolygon(QPolygonF([QPointF(c[0], c[1]), QPointF(c[2], c[3]), QPointF(c[4], c[5])]))
            else:
                _, pen = self._style(rgb, lvl, al, wd)
                painter.setPen(pen)
                painter.drawLine(QPointF(c[0], c[1]), QPointF(c[2], c[3]))
        return B

    def _np_geometry(self, o):
        """NumPy arrays of an object (vertices, triangles, per-triangle colours, segments); cached on the object."""
        np = accel.np_or_none()
        key = (len(o.verts), len(o.tris), len(o.segs), len(o.tri_colors) if o.tri_colors is not None else -1)
        c = o._np
        if c is None or c["key"] != key:
            c = {"key": key,
                 "V": np.asarray(o.verts, dtype=float).reshape(-1, 3),
                 "T": np.asarray(o.tris, dtype=np.int64).reshape(-1, 3),
                 "tc": np.asarray(o.tri_colors, dtype=float).reshape(-1, 3)
                 if o.tri_colors is not None and len(o.tri_colors) == len(o.tris) and o.tris else None,
                 "N": self._numpy_vertex_normals(np, o) if o.smooth and o.tris else None,
                 "S": np.asarray([(a, b) for a, b, _ in o.segs], dtype=float).reshape(-1, 2, 3),
                 "SC": np.asarray([col for _, _, col in o.segs], dtype=float).reshape(-1, 3)}
            o._np = c
        return c

    @staticmethod
    def _numpy_vertex_normals(np, o):
        """Area weighted vertex normals (unit length) of an object, for smooth shading."""
        V = np.asarray(o.verts, dtype=float).reshape(-1, 3)
        T = np.asarray(o.tris, dtype=np.int64).reshape(-1, 3)
        fn = np.cross(V[T[:, 1]] - V[T[:, 0]], V[T[:, 2]] - V[T[:, 0]])          # length = 2 x area
        acc = np.zeros_like(V)
        for k in range(3):
            np.add.at(acc, T[:, k], fn)
        ln = np.sqrt((acc * acc).sum(axis=1))
        ln[ln == 0] = 1.0
        return acc / ln[:, None]

    def _zbuffer_image(self, B, scale):
        """The scene rendered by the software Z-buffer as a QImage the size of the target (premultiplied RGBA).

        Raises zbuffer.ZBufferUnavailable when NumPy is missing or the scene is too large."""
        np = accel.np_or_none()
        if np is None:
            raise zbuffer.ZBufferUnavailable("NumPy is not available.")
        cam = {"pos": B.pos, "fwd": B.fwd, "right": B.right, "up": B.up, "cx": B.cx * scale, "cy": B.cy * scale,
               "f": B.f * scale}
        user_planes = self._clip_planes()
        planes = user_planes + [zbuffer.near_plane(cam, B.near)]
        tri_parts, rgb_parts, alpha_parts, smooth_parts, seg_parts, seg_rgb, seg_w = [], [], [], [], [], [], []
        total = 0
        for o in self.objects:
            if not o.visible:
                continue
            g = self._np_geometry(o)
            if g["T"].shape[0]:
                total += g["T"].shape[0]
                if total > zbuffer.MAX_PRIMITIVES:
                    raise zbuffer.ZBufferUnavailable("The scene has too many triangles / lines for the Z-buffer.")
                n = g["T"].shape[0]
                corners = g["V"][g["T"]]
                normals = g["N"][g["T"]] if g["N"] is not None else np.zeros_like(corners)
                tri_parts.append(np.concatenate([corners, normals], axis=2))       # x y z + normal, cut together
                smooth_parts.append(np.full(n, g["N"] is not None))
                rgb_parts.append(g["tc"] if g["tc"] is not None else np.tile(np.asarray(o.color, dtype=float), (n, 1)))
                alpha_parts.append(np.full(n, float(o.opacity)))
            if g["S"].shape[0]:
                total += 2 * g["S"].shape[0]
                if total > zbuffer.MAX_PRIMITIVES:
                    raise zbuffer.ZBufferUnavailable("The scene has too many triangles / lines for the Z-buffer.")
                seg_parts.append(g["S"])
                seg_rgb.append(g["SC"])
                seg_w.append(np.full(g["S"].shape[0], float(o.seg_width)))
        tris = np.concatenate(tri_parts) if tri_parts else np.zeros((0, 3, 6))
        rgb = np.concatenate(rgb_parts) if rgb_parts else np.zeros((0, 3))
        alpha = np.concatenate(alpha_parts) if alpha_parts else np.zeros(0)
        smooth = np.concatenate(smooth_parts) if smooth_parts else np.zeros(0, dtype=bool)
        tris, ids, cuts = zbuffer.clip_triangles(tris, np.arange(tris.shape[0]), planes)
        if not tris.shape[0]:
            tri_rgba = np.zeros((0, 4))
        elif smooth.any():                                       # Gouraud shading: a colour for every vertex
            tri_rgba = zbuffer.shade_smooth(tris, rgb[ids], alpha[ids], B.fwd, smooth[ids])
        else:
            tri_rgba = zbuffer.shade(tris[:, :, :3], rgb[ids], alpha[ids], B.fwd)
        tris = tris[:, :, :3]
        if seg_parts:
            segs = np.concatenate(seg_parts)
            segs, sid = zbuffer.clip_segments(segs, planes)
            colors = np.concatenate(seg_rgb)[sid] / 255.0
            widths = np.concatenate(seg_w)[sid]
        else:
            segs, colors, widths = np.zeros((0, 2, 3)), np.zeros((0, 3)), np.zeros(0)
        if cuts.shape[0]:                                        # outline where a clipping plane cuts a surface
            cuts, _ = zbuffer.clip_segments(cuts, [pl for pl in planes if not pl[2]])
            segs = np.concatenate([segs, cuts])
            colors = np.concatenate([colors, np.tile(np.asarray(CUT_OUTLINE_COLOR, dtype=float) / 255.0, (len(cuts), 1))])
            widths = np.concatenate([widths, np.full(len(cuts), 2.0)])
        seg_rgba = np.concatenate([colors, np.ones((len(colors), 1))], axis=1)
        w, h = max(1, int(round(B.w * scale))), max(1, int(round(B.h * scale)))
        if w * h > MAX_ZBUFFER_PIXELS:
            raise zbuffer.ZBufferUnavailable("The image is too large for the Z-buffer.")
        ssaa = 2 if self.depth_mode == "zbuffer2x" and w * h * 4 <= MAX_ZBUFFER_PIXELS else 1   # smoothing needs 4x
        img = zbuffer.rasterize(w, h, tris, tri_rgba, segs, seg_rgba, widths, cam, ssaa=ssaa)
        arr = zbuffer.to_rgba8(img)
        return QImage(arr.tobytes(), w, h, 4 * w, QImage.Format.Format_RGBA8888_Premultiplied).copy()

    def _draw_bbox(self, painter, B):
        b = self.scene_bounds()
        if b is None:
            return
        x0, x1, y0, y1, z0, z1 = b
        corners = [(x, y, z) for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)]
        P = self._project(corners, B)
        col = QColor(255, 255, 255, 90) if self.dark else QColor(60, 60, 60, 90)
        painter.setPen(QPen(col, 1))
        edges = [(0, 1), (2, 3), (4, 5), (6, 7), (0, 2), (1, 3), (4, 6), (5, 7), (0, 4), (1, 5), (2, 6), (3, 7)]
        for a, c in edges:
            if P[a] and P[c]:
                painter.drawLine(QPointF(P[a][0], P[a][1]), QPointF(P[c][0], P[c][1]))
        painter.setPen(QColor(220, 220, 220) if self.dark else QColor(40, 40, 40))
        painter.setFont(QFont("Sans", 8))

        def label(i, j, text):
            if P[i] and P[j]:
                painter.drawText(QPointF((P[i][0] + P[j][0]) / 2 + 4, (P[i][1] + P[j][1]) / 2 - 4), text)
        label(0, 1, "X: %.1f … %.1f" % (x0, x1))
        label(1, 3, "Y: %.1f … %.1f" % (y0, y1))
        label(0, 4, "Z: %.1f … %.1f" % (z0, z1))

    def _full_render(self, scale=1, transparent=False):
        w, h = max(1, self.width()), max(1, self.height())
        img = QImage(w * scale, h * scale, QImage.Format.Format_ARGB32_Premultiplied)
        if transparent:
            img.fill(0)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.scale(scale, scale)
        if not transparent:
            self._paint_background(p)
        B = self._basis()
        self._draw_bbox(p, B)
        drawn = False
        if self.depth_mode != "painter":
            try:
                zimg = self._zbuffer_image(B, scale)
                p.save()
                p.resetTransform()
                p.drawImage(0, 0, zimg)
                p.restore()
                drawn = True
                self._zfail = None
            except zbuffer.ZBufferUnavailable as exc:
                self._note_zfail(str(exc))
            except Exception as exc:  # noqa: BLE001 - any failure of the NumPy path: draw with the painter instead
                self._note_zfail("Z-buffer failed (%s)" % exc)
        if not drawn:
            self._render_scene(p, fast=False)
        self._draw_labels(p, B)
        p.end()
        return img

    def _note_zfail(self, reason):
        """The painter's algorithm is used instead of the Z-buffer; tell the user once per reason."""
        if reason != self._zfail:
            self._zfail = reason
            self.statusMessage.emit(tr_msg("Z-buffer not used: %s The painter's algorithm is used instead." % reason))

    def _paint_background(self, p):
        top = QColor(self.bg)
        bot = QColor(self.bg).darker(115) if not self.dark else QColor(self.bg).lighter(120)
        g = QLinearGradient(0, 0, 0, self.height())
        g.setColorAt(0, top)
        g.setColorAt(1, bot)
        p.fillRect(self.rect(), QBrush(g))

    def _draw_labels(self, p, B):
        if not self.labels:
            return
        P = self._project([lab[0] for lab in self.labels], B)
        p.setPen(QColor(255, 255, 255) if self.dark else QColor(0, 0, 0))
        p.setFont(QFont("Sans", 7))
        for pt, (_, text) in zip(P, self.labels, strict=False):
            if pt:
                p.drawText(QPointF(pt[0] + 3, pt[1] - 3), text)

    def paintEvent(self, ev):
        p = QPainter(self)
        if self._interacting:
            self._paint_background(p)
            B = self._basis()
            self._draw_bbox(p, B)
            self._render_scene(p, fast=True)
        else:
            if self._cache is None or self._cache.size() != self.size():
                self._cache = self._full_render()
            p.drawImage(0, 0, self._cache)
            B = self._basis()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._draw_triad(p, B)
        self._draw_legend(p)
        self._draw_digitizing(p, B)
        p.end()

    def _draw_triad(self, p, B):
        ox, oy, L = 40, self.height() - 40, 28
        for vec, col, name in (((1, 0, 0), QColor(220, 50, 50), "X"), ((0, 1, 0), QColor(40, 170, 60), "Y"),
                               ((0, 0, 1), QColor(50, 90, 230), "Z")):
            sx = sum(vec[i] * B.right[i] for i in range(3))
            sy = sum(vec[i] * B.up[i] for i in range(3))
            p.setPen(QPen(col, 2))
            p.drawLine(QPointF(ox, oy), QPointF(ox + L * sx, oy - L * sy))
            p.drawText(QPointF(ox + (L + 6) * sx - 3, oy - (L + 6) * sy + 4), name)

    def _draw_legend(self, p):
        lg = self.legend
        if not lg:
            return
        p.setFont(QFont("Sans", 8))
        fg = QColor(240, 240, 240) if self.dark else QColor(20, 20, 20)
        x, y = 10, 10
        p.setPen(fg)
        p.drawText(QPointF(x, y + 10), lg.get("title", ""))
        y += 18
        if "items" in lg:
            for label, rgb in lg["items"][:25]:
                p.setBrush(QColor(*rgb))
                p.setPen(QPen(fg, 0.5))
                p.drawRect(QRectF(x, y, 12, 12))
                p.setPen(fg)
                p.drawText(QPointF(x + 18, y + 10), str(label))
                y += 16
        elif "range" in lg:
            vmin, vmax = lg["range"]
            n = 40
            for i in range(n):
                c = ramp_color(1 - i / (n - 1))
                p.fillRect(QRectF(x, y + i * 3, 14, 3), QColor(*c))
            p.setPen(fg)
            p.drawText(QPointF(x + 20, y + 10), fmt_num(vmax))
            p.drawText(QPointF(x + 20, y + n * 3), fmt_num(vmin))

    def _draw_digitizing(self, p, B):
        if self._digit is None:
            return
        p.setPen(QColor(255, 255, 255) if self.dark else QColor(0, 0, 0))
        p.setFont(QFont("Sans", 9))
        p.drawText(QPointF(10, self.height() - 10),
                   tr("Section: left click = add point (Shift = no snapping) · "
                      "right click / Enter = finish · Esc = cancel"))
        if not self._digit:
            return
        P = self._project(self._digit, B)
        p.setPen(QPen(QColor(255, 140, 0), 2))
        pts = [q for q in P if q]
        for a, b in zip(pts, pts[1:], strict=False):
            p.drawLine(QPointF(a[0], a[1]), QPointF(b[0], b[1]))
        p.setBrush(QColor(255, 255, 0))
        for q in pts:
            p.drawEllipse(QPointF(q[0], q[1]), 4, 4)

    # ------------------------------------------------------------ interakce
    @staticmethod
    def _pos(e):
        return e.position() if hasattr(e, "position") else QPointF(e.pos())

    def _begin_interaction(self):
        self._interacting = True
        self._settle.stop()

    def _finish_interaction(self):
        self._interacting = False
        self._cache = None
        self.update()

    def mousePressEvent(self, e):
        self.setFocus()
        self._last = self._pos(e)
        self._press = self._last
        self._moved = False
        self._button = e.button()

    def mouseMoveEvent(self, e):
        if self._last is None:
            return
        pos = self._pos(e)
        dx, dy = pos.x() - self._last.x(), pos.y() - self._last.y()
        if not self._moved and (abs(pos.x() - self._press.x()) + abs(pos.y() - self._press.y())) < 4:
            return
        self._moved = True
        self._last = pos
        self._begin_interaction()
        pan = (self._button in (Qt.MouseButton.MiddleButton, Qt.MouseButton.RightButton) or
               bool(e.modifiers() & Qt.KeyboardModifier.ControlModifier))
        if pan:
            B = self._basis()
            s = self.dist / B.f
            for i in range(3):
                self.target[i] += (-B.right[i] * dx + B.up[i] * dy) * s
        else:
            self.yaw -= math.radians(dx * 0.4)
            self.pitch = max(math.radians(-89.9), min(math.radians(89.9), self.pitch + math.radians(dy * 0.4)))
        self.update()

    def mouseReleaseEvent(self, e):
        was_click = not self._moved
        btn = self._button
        self._last = None
        if self._moved:
            self._settle.start()
        if was_click and self._digit is not None:
            if btn == Qt.MouseButton.LeftButton:
                pos = self._pos(e)
                snap = not bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier)
                pt = self.pick(pos.x(), pos.y(), snap)
                if pt is None:
                    self.statusMessage.emit(tr_msg("The section cannot be placed at the clicked location."))
                else:
                    self._digit.append(pt[:3])
                    self.statusMessage.emit(tr_msg("Point %d: %.2f, %.2f, %.2f%s" % (
                        len(self._digit), pt[0], pt[1], pt[2], tr(" (snapped)") if pt[3] else "")))
                    self.update()
            elif btn == Qt.MouseButton.RightButton:
                self.finish_digitizing()

    def wheelEvent(self, e):
        steps = e.angleDelta().y() / 120.0
        self.dist = max(1e-6, self.dist * (0.88 ** steps))
        self._begin_interaction()
        self._settle.start()
        self.update()

    def mouseDoubleClickEvent(self, e):
        if self._digit is None:
            self.fit()

    def keyPressEvent(self, e):
        if self._digit is not None:
            if e.key() == Qt.Key.Key_Escape:
                self.cancel_digitizing()
                return
            if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.finish_digitizing()
                return
        super().keyPressEvent(e)

    def resizeEvent(self, e):
        self._cache = None
        super().resizeEvent(e)

    # ------------------------------------------------------------ digitalizace
    def start_digitizing(self):
        self._digit = []
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.update()

    def is_digitizing(self):
        return self._digit is not None

    def cancel_digitizing(self):
        self._digit = None
        self.unsetCursor()
        self.update()
        self.digitizingCancelled.emit()

    def finish_digitizing(self):
        pts = self._digit
        self._digit = None
        self.unsetCursor()
        self.update()
        if pts is not None and len(pts) >= 2:
            self.digitized.emit(pts)
        else:
            self.digitizingCancelled.emit()

    # ------------------------------------------------------------ picking
    def pick(self, sx, sy, snap=True, snap_px=12.0):
        """Returns (x,y,z,snapped) or None. Snaps to vertices of pickable meshes,
        otherwise intersects the ray with triangles, otherwise with a horizontal plane at the target height."""
        B = self._basis()
        pick_objs = [o for o in self.objects if o.visible and o.pickable and o.tris]
        if snap:
            best, bd = None, snap_px * snap_px
            for o in pick_objs:
                P = self._project(o.verts, B)
                for v, q in zip(o.verts, P, strict=False):
                    if q is None:
                        continue
                    d = (q[0] - sx) ** 2 + (q[1] - sy) ** 2
                    if d < bd:
                        bd, best = d, v
            if best is not None:
                return (best[0], best[1], best[2], True)
        dx = (sx - B.cx) / B.f
        dy = (B.cy - sy) / B.f
        d = tuple(B.fwd[i] + dx * B.right[i] + dy * B.up[i] for i in range(3))
        o = B.pos
        best_t = None
        for obj in pick_objs:
            if obj.bounds and not self._ray_hits_box(o, d, obj.bounds):
                continue                       # the ray misses the whole object - do not test its triangles
            v = obj.verts
            for a, b, c in obj.tris:
                t = self._ray_tri(o, d, v[a], v[b], v[c])
                if t is not None and (best_t is None or t < best_t):
                    best_t = t
        if best_t is not None:
            return (o[0] + d[0] * best_t, o[1] + d[1] * best_t, o[2] + d[2] * best_t, False)
        if abs(d[2]) > 1e-9:
            t = (self.target[2] - o[2]) / d[2]
            if t > 0:
                return (o[0] + d[0] * t, o[1] + d[1] * t, self.target[2], False)
        return None

    @staticmethod
    def _ray_hits_box(o, d, b):
        """Fast ray x box test (slab method)."""
        tmin, tmax = 0.0, float("inf")
        for i in range(3):
            lo, hi = b[2 * i], b[2 * i + 1]
            if abs(d[i]) < 1e-12:
                if o[i] < lo or o[i] > hi:
                    return False
                continue
            t1, t2 = (lo - o[i]) / d[i], (hi - o[i]) / d[i]
            if t1 > t2:
                t1, t2 = t2, t1
            tmin, tmax = max(tmin, t1), min(tmax, t2)
            if tmin > tmax:
                return False
        return True

    @staticmethod
    def _ray_tri(o, d, a, b, c):
        e1 = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
        e2 = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
        px, py, pz = d[1] * e2[2] - d[2] * e2[1], d[2] * e2[0] - d[0] * e2[2], d[0] * e2[1] - d[1] * e2[0]
        det = e1[0] * px + e1[1] * py + e1[2] * pz
        if -1e-12 < det < 1e-12:
            return None
        inv = 1.0 / det
        tx, ty, tz = o[0] - a[0], o[1] - a[1], o[2] - a[2]
        u = (tx * px + ty * py + tz * pz) * inv
        if u < 0 or u > 1:
            return None
        qx, qy, qz = ty * e1[2] - tz * e1[1], tz * e1[0] - tx * e1[2], tx * e1[1] - ty * e1[0]
        v = (d[0] * qx + d[1] * qy + d[2] * qz) * inv
        if v < 0 or u + v > 1:
            return None
        t = (e2[0] * qx + e2[1] * qy + e2[2] * qz) * inv
        return t if t > 0 else None
