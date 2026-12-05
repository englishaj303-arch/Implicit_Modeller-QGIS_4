"""2D widgets drawn with QPainter: section view (2D View) and charts (Charts)."""
from qgis.PyQt.QtCore import QPointF, QRectF, Qt
from qgis.PyQt.QtGui import QBrush, QColor, QFont, QPainter, QPen, QPolygonF
from qgis.PyQt.QtWidgets import QWidget

from ..core.i18n import tr, tr_msg
from ..core.util import fmt_num, nice_ticks


class _Themed(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.dark = False
        self.bg = QColor(255, 255, 255)
        self.setMinimumSize(200, 160)

    def set_theme(self, dark, bg=None):
        self.dark = dark
        if bg is not None:
            self.bg = QColor(bg)
        self.update()

    @property
    def fg(self):
        return QColor(235, 235, 235) if self.dark else QColor(30, 30, 30)

    @property
    def grid(self):
        return QColor(255, 255, 255, 45) if self.dark else QColor(0, 0, 0, 40)


class SectionView(_Themed):
    """Section in coordinates (distance along the trace, elevation), 1:1 aspect ratio."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.section = None
        self.profile = []      # [(u0,z0,u1,z1,rgb)]
        self.blocks = []       # block-model rectangles [(u0,z0,u1,z1,rgb)] drawn behind the section
        self.scale = None
        self.off = [0.0, 0.0]
        self._last = None
        self.vexag = 1.0

    def set_section(self, section, profile, blocks=None):
        self.section, self.profile, self.blocks, self.scale = section, profile, blocks or [], None
        self.update()

    def clear(self):
        self.set_section(None, [])

    def _fit(self):
        s = self.section
        ztop = max(p[3] for p in s.samples)
        zb = s.zbottom
        w = max(s.length, 1e-6)
        h = max(ztop - zb, 1e-6)
        m = 50
        sc = min((self.width() - 2 * m) / w, (self.height() - 2 * m) / (h * self.vexag))
        self.scale = max(sc, 1e-9)
        free_h = self.height() - 2 * m - h * self.scale * self.vexag
        self.off = [m + (self.width() - 2 * m - w * self.scale) / 2,
                    self.height() - m - free_h / 2 + zb * self.scale * self.vexag]

    def _pt(self, u, z):
        return QPointF(self.off[0] + u * self.scale, self.off[1] - z * self.scale * self.vexag)

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), self.bg)
        p.setPen(self.fg)
        if self.section is None or not self.section.samples:
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter,
                       tr("No section yet.\nCreate one in the Topography panel (Create Section)."))
            p.end()
            return
        if self.scale is None:
            self._fit()
        s = self.section
        poly = [self._pt(u, zt) for u, _, _, zt in s.samples] + [self._pt(s.samples[-1][0], s.zbottom),
                                                                   self._pt(0, s.zbottom)]
        c = QColor(*s.color)
        c.setAlpha(70)
        p.setBrush(QBrush(c))
        p.setPen(QPen(QColor(*s.color), 1.5))
        p.drawPolygon(QPolygonF(poly))
        # block model (behind topography and holes)
        p.setPen(Qt.PenStyle.NoPen)
        for u0, z0, u1, z1, rgb in self.blocks:
            col = QColor(*rgb)
            col.setAlpha(170)
            p.setBrush(col)
            a, b = self._pt(u0, z1), self._pt(u1, z0)
            p.drawRect(QRectF(a.x(), a.y(), b.x() - a.x(), b.y() - a.y()))
        # topography
        p.setPen(QPen(self.fg, 2))
        pts = [self._pt(u, zt) for u, _, _, zt in s.samples]
        for a, b in zip(pts, pts[1:]):
            p.drawLine(a, b)
        # drillholes
        for u0, z0, u1, z1, rgb in self.profile:
            pen = QPen(QColor(*rgb), 4)
            pen.setCapStyle(Qt.PenCapStyle.FlatCap)
            p.setPen(pen)
            p.drawLine(self._pt(u0, z0), self._pt(u1, z1))
        self._axes(p)
        p.setPen(self.fg)
        p.drawText(QPointF(10, 16), tr_msg("%s  ·  length %s m  ·  bottom %s m a.s.l."
                                           % (tr_msg(s.name), fmt_num(s.length), fmt_num(s.zbottom))))
        p.end()

    def _axes(self, p):
        s = self.section
        p.setFont(QFont("Sans", 8))
        p.setPen(self.fg)
        x0 = self._pt(0, 0).x()
        ymax_px = self.height() - 22
        fm = p.fontMetrics()
        for t in nice_ticks(0, s.length, 8):
            x = self._pt(t, 0).x()
            txt = fmt_num(t)
            p.drawLine(QPointF(x, ymax_px), QPointF(x, ymax_px + 4))
            p.drawText(QPointF(x - fm.horizontalAdvance(txt) / 2.0, ymax_px + 16), txt)
        zt = max(q[3] for q in s.samples)
        for t in nice_ticks(s.zbottom, zt, 8):
            y = self._pt(0, t).y()
            txt = fmt_num(t)
            p.drawLine(QPointF(x0 - 4, y), QPointF(x0, y))
            p.drawText(QPointF(max(2.0, x0 - 8 - fm.horizontalAdvance(txt)), y + 4), txt)

    def wheelEvent(self, e):
        if self.section is None or not self.section.samples:
            return
        if self.scale is None:
            self._fit()
        f = 1.15 if e.angleDelta().y() > 0 else 1 / 1.15
        pos = e.position() if hasattr(e, "position") else QPointF(e.pos())
        self.off[0] = pos.x() - (pos.x() - self.off[0]) * f
        self.off[1] = pos.y() - (pos.y() - self.off[1]) * f
        self.scale = min(1e7, max(1e-7, self.scale * f))     # limits against overflow/underflow
        self.update()

    def mousePressEvent(self, e):
        self._last = e.position() if hasattr(e, "position") else QPointF(e.pos())

    def mouseMoveEvent(self, e):
        if self._last is None or self.scale is None:
            return
        pos = e.position() if hasattr(e, "position") else QPointF(e.pos())
        self.off[0] += pos.x() - self._last.x()
        self.off[1] += pos.y() - self._last.y()
        self._last = pos
        self.update()

    def mouseReleaseEvent(self, e):
        self._last = None

    def mouseDoubleClickEvent(self, e):
        self.scale = None
        self.update()

    def resizeEvent(self, e):
        self.scale = None
        super().resizeEvent(e)


class ChartCanvas(_Themed):
    """Histogram and scatter plot with a trend line."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.mode = None
        self.data = None

    def set_histogram(self, edges, counts, xlabel, title):
        self.mode, self.data = "hist", (edges, counts, xlabel, title)
        self.update()

    def set_scatter(self, xs, ys, fit, xlabel, ylabel):
        self.mode, self.data = "scatter", (xs, ys, fit, xlabel, ylabel)
        self.update()

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), self.bg)
        p.setPen(self.fg)
        if self.mode is None:
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter,
                       tr("Choose a table and fields in the Charts section to create a chart."))
            p.end()
            return
        L, R, T, B = 64, 16, 30, 46
        rect = QRectF(L, T, max(10, self.width() - L - R), max(10, self.height() - T - B))
        if self.mode == "hist":
            edges, counts, xlabel, title = self.data
            if len(edges) < 2 or not counts:
                p.end()
                return
            xmin, xmax, ymin, ymax = edges[0], edges[-1], 0, max(max(counts), 1) * 1.05
            if xmax <= xmin:
                xmax = xmin + 1.0
            ylabel = tr("count")
        else:
            xs, ys, fit, xlabel, ylabel = self.data
            title = ""
            if not xs or not ys:
                p.end()
                return
            xmin, xmax, ymin, ymax = min(xs), max(xs), min(ys), max(ys)
            if xmax == xmin:
                xmax += 1
            if ymax == ymin:
                ymax += 1
            pad = 0.03 * (ymax - ymin)
            ymin, ymax = ymin - pad, ymax + pad

        def X(v):
            return rect.left() + (v - xmin) / (xmax - xmin) * rect.width()

        def Y(v):
            return rect.bottom() - (v - ymin) / (ymax - ymin) * rect.height()

        p.setFont(QFont("Sans", 8))
        for t in nice_ticks(xmin, xmax, 8):
            p.setPen(QPen(self.grid, 1))
            p.drawLine(QPointF(X(t), rect.top()), QPointF(X(t), rect.bottom()))
            p.setPen(self.fg)
            p.drawText(QPointF(X(t) - 14, rect.bottom() + 15), fmt_num(t))
        for t in nice_ticks(ymin, ymax, 6):
            p.setPen(QPen(self.grid, 1))
            p.drawLine(QPointF(rect.left(), Y(t)), QPointF(rect.right(), Y(t)))
            p.setPen(self.fg)
            p.drawText(QPointF(4, Y(t) + 4), fmt_num(t))
        p.setPen(QPen(self.fg, 1))
        p.drawRect(rect)
        p.drawText(QPointF(rect.center().x() - 30, self.height() - 8), xlabel)
        p.save()
        p.translate(12, rect.center().y() + 20)
        p.rotate(-90)
        p.drawText(QPointF(0, 0), ylabel)
        p.restore()
        if title:
            p.drawText(QPointF(L, 18), title)
        if self.mode == "hist":
            p.setBrush(QColor(55, 126, 184, 200))
            p.setPen(QPen(self.fg, 0.8))
            for i, c in enumerate(counts):
                p.drawRect(QRectF(X(edges[i]), Y(c), X(edges[i + 1]) - X(edges[i]), rect.bottom() - Y(c)))
        else:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(228, 26, 28, 130))
            stride = max(1, len(xs) // 20000)      # draw at most ~20,000 points (performance)
            for x, y in zip(xs[::stride], ys[::stride]):
                p.drawEllipse(QPointF(X(x), Y(y)), 2.6, 2.6)
            if fit:
                slope, icpt, r2 = fit
                p.setPen(QPen(QColor(20, 20, 20) if not self.dark else QColor(255, 255, 0), 2))
                p.drawLine(QPointF(X(xmin), Y(slope * xmin + icpt)), QPointF(X(xmax), Y(slope * xmax + icpt)))
                p.setPen(self.fg)
                p.drawText(QPointF(L + 8, T + 16), "y = %s·x + %s   R² = %.3f" % (fmt_num(slope), fmt_num(icpt), r2))
        p.end()
