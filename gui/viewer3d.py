"""Simple software-rendered 3D viewer based on QPainter.

Reason: the plugin must not have external dependencies (no PyVista/VTK/OpenGL). The viewer
uses the painter's algorithm (triangles sorted by depth) and flat shading;
while rotating, a simplified version is drawn for smoothness and the full
quality version after the mouse is released.
"""
import math

from qgis.PyQt.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from qgis.PyQt.QtGui import QBrush, QColor, QFont, QImage, QLinearGradient, QPainter, QPen, QPolygonF
from qgis.PyQt.QtWidgets import QWidget

from ..core.i18n import tr, tr_msg
from ..core.util import fmt_num, ramp_color

FOV = math.radians(40.0)


class SceneObject:
    def __init__(self, name, group, verts=None, tris=None, segs=None, color=(160, 160, 160),
                 opacity=1.0, pickable=False, seg_width=3.0, lod=None, tri_colors=None):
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
        rx, ry, rz = f[1] * 1 - f[2] * 0, f[2] * 0 - f[0] * 1, 0.0   # fwd × (0,0,1)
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
        for o in self.objects:
            if not o.visible:
                continue
            if o.tris:
                verts, tris, ns = o.mesh(fast)
                tc = o.tri_colors if (o.tri_colors is not None and len(o.tri_colors) == len(tris)) else None
                P = self._project(verts, B)
                rgb = tuple(o.color)
                al = o.opacity
                for t in range(0, len(tris), stride):
                    a, b, c = tris[t]
                    pa, pb, pc = P[a], P[b], P[c]
                    if pa is None or pb is None or pc is None:
                        continue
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

    def _full_render(self):
        img = QImage(max(1, self.width()), max(1, self.height()), QImage.Format.Format_ARGB32_Premultiplied)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._paint_background(p)
        B = self._basis()
        self._draw_bbox(p, B)
        self._render_scene(p, fast=False)
        self._draw_labels(p, B)
        p.end()
        return img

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
        for pt, (_, text) in zip(P, self.labels):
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
        for a, b in zip(pts, pts[1:]):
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
                for v, q in zip(o.verts, P):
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
