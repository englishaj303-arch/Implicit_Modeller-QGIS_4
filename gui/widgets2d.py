"""2D widgets drawn with QPainter: section view (2D View) and charts (Charts)."""
from qgis.PyQt.QtCore import QMarginsF, QPointF, QRectF, QSize, QSizeF, Qt, pyqtSignal
from qgis.PyQt.QtGui import QBrush, QColor, QFont, QPageSize, QPainter, QPainterPath, QPdfWriter, QPen, QPolygonF
from qgis.PyQt.QtSvg import QSvgGenerator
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


TIE_COLOR = (200, 0, 200)


class SectionView(_Themed):
    """Section in coordinates (distance along the trace, elevation); the trace may bend (polyline section), the view
    shows it unfolded. Drawn: block rectangles, the intersections with geological bodies / grade shells as closed
    coloured polygons, topography, bends, tie-lines (where other sections cross) and the drillholes.

    Interpretation: in the mode 'point' a click emits pointPicked(u, z), in the mode 'line' the clicks build a polyline
    (the draft) that lineFinished([(u, z), ...]) hands over on a double click, a right click or Enter; a drag
    pans, so clicking and moving the view do not get in each other's way."""

    pointPicked = pyqtSignal(float, float)
    lineFinished = pyqtSignal(list)
    CLICK_PIXELS = 4

    def __init__(self, parent=None):
        super().__init__(parent)
        self.mode = "off"      # 'off' | 'point' | 'line'
        self.draft = []        # [(u, z)] vertices of the line being drawn
        self.interp = []       # [(kind, label, [(u, z)], rgb)] saved interpretation points / contacts in this section
        self._press = None
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.section = None
        self.profile = []      # [(u0,z0,u1,z1,rgb)]
        self.blocks = []       # block-model rectangles [(u0,z0,u1,z1,rgb)] drawn behind the section
        self.bodies = []       # [(name, rgb, fills [[(u,z)]], lines [[(u,z)]])] cuts of bodies and shells
        self.ties = []         # [(u, label, (x, y))] where other sections cross this one
        self.show_bends = True
        self.show_ties = True
        self.show_inset = True
        self.scale = None
        self.off = [0.0, 0.0]
        self._last = None
        self.vexag = 1.0

    def set_section(self, section, profile, blocks=None, bodies=None, ties=None):
        self.section, self.profile, self.blocks, self.scale = section, profile, blocks or [], None
        self.bodies, self.ties = bodies or [], ties or []
        self.update()

    def clear(self):
        self.set_section(None, [])

    def _fit(self, width=None, height=None):
        s = self.section
        width = self.width() if width is None else width
        height = self.height() if height is None else height
        ztop = max(p[3] for p in s.samples)
        zb = s.zbottom
        w = max(s.length, 1e-6)
        h = max(ztop - zb, 1e-6)
        m = 50
        sc = min((width - 2 * m) / w, (height - 2 * m) / (h * self.vexag))
        self.scale = max(sc, 1e-9)
        free_h = height - 2 * m - h * self.scale * self.vexag
        self.off = [m + (width - 2 * m - w * self.scale) / 2,
                    height - m - free_h / 2 + zb * self.scale * self.vexag]

    def _pt(self, u, z):
        return QPointF(self.off[0] + u * self.scale, self.off[1] - z * self.scale * self.vexag)

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), self.bg)
        if self.section is None or not self.section.samples:
            p.setPen(self.fg)
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter,
                       tr("No section yet.\nCreate one in the Topography panel (Create Section)."))
            p.end()
            return
        if self.scale is None:
            self._fit()
        self._draw(p, self.width(), self.height(), self.fg)
        p.end()

    # ------------------------------------------------------------ drawing (also used by the exports)
    def _draw(self, p, width, height, fg, live=True):
        s = self.section
        p.setPen(fg)
        poly = [self._pt(u, zt) for u, _, _, zt in s.samples] + [self._pt(s.samples[-1][0], s.zbottom),
                                                                 self._pt(0, s.zbottom)]
        c = QColor(*s.color)
        c.setAlpha(70)
        p.setBrush(QBrush(c))
        p.setPen(QPen(QColor(*s.color), 1.5))
        p.drawPolygon(QPolygonF(poly))
        # block model (behind topography and holes)
        p.setPen(Qt.PenStyle.NoPen)
        for block in self.blocks:
            col = QColor(*block[-1])
            col.setAlpha(170)
            p.setBrush(col)
            if len(block) == 2:                          # outline of a block of a rotated grid
                p.drawPolygon(QPolygonF([self._pt(u, z) for u, z in block[0]]))
                continue
            u0, z0, u1, z1 = block[:4]
            a, b = self._pt(u0, z1), self._pt(u1, z0)
            p.drawRect(QRectF(a.x(), a.y(), b.x() - a.x(), b.y() - a.y()))
        self._draw_bodies(p)
        # topography
        p.setPen(QPen(fg, 2))
        pts = [self._pt(u, zt) for u, _, _, zt in s.samples]
        for a, b in zip(pts, pts[1:], strict=False):
            p.drawLine(a, b)
        self._draw_markers(p)
        # drillholes
        for u0, z0, u1, z1, rgb in self.profile:
            pen = QPen(QColor(*rgb), 4)
            pen.setCapStyle(Qt.PenCapStyle.FlatCap)
            p.setPen(pen)
            p.drawLine(self._pt(u0, z0), self._pt(u1, z1))
        self._draw_interpretation(p, fg, live)
        self._axes(p, height, fg)
        p.setPen(fg)
        p.drawText(QPointF(10, 16), tr_msg("%s  ·  length %s m  ·  bottom %s m a.s.l."
                                           % (tr_msg(s.name), fmt_num(s.length), fmt_num(s.zbottom))))
        if self.show_inset:
            self._draw_inset(p, width, fg)

    def _draw_interpretation(self, p, fg, live):
        """Interpretation: unit points (a dot in the unit colour), contacts (dashed orange line + vertices) and, while
        drawing, the draft line."""
        for kind, label, pts, rgb in self.interp:
            if not pts:
                continue
            if kind == "contact":
                p.setPen(QPen(QColor(*rgb), 2.2, Qt.PenStyle.DashLine))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawPolyline(QPolygonF([self._pt(u, z) for u, z in pts]))
                p.setPen(QPen(fg, 1))
                p.setBrush(QColor(*rgb))
                for u, z in pts:
                    p.drawEllipse(self._pt(u, z), 3.5, 3.5)
            else:
                p.setPen(QPen(fg, 1.4))
                p.setBrush(QColor(*rgb))
                for u, z in pts:
                    p.drawEllipse(self._pt(u, z), 6.0, 6.0)
            q = self._pt(*pts[0])
            p.setPen(fg)
            p.drawText(QPointF(q.x() + 8, q.y() - 6), label)
        if live and self.draft:
            p.setPen(QPen(QColor(0, 120, 255), 2.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            if len(self.draft) > 1:
                p.drawPolyline(QPolygonF([self._pt(u, z) for u, z in self.draft]))
            p.setBrush(QColor(0, 120, 255))
            for u, z in self.draft:
                p.drawEllipse(self._pt(u, z), 4.0, 4.0)

    def _draw_bodies(self, p):
        """Cuts of the geological bodies / grade shells: closed polygons (even-odd, so holes stay empty) + outline."""
        for _name, rgb, fills, lines in self.bodies:
            path = QPainterPath()
            path.setFillRule(Qt.FillRule.OddEvenFill)
            for poly in fills:
                path.addPolygon(QPolygonF([self._pt(u, z) for u, z in poly]))
                path.closeSubpath()
            fill = QColor(*rgb)
            fill.setAlpha(120)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(fill)
            p.drawPath(path)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(*rgb).darker(140), 1.4))
            for line in lines:
                p.drawPolyline(QPolygonF([self._pt(u, z) for u, z in line]))

    def _draw_markers(self, p):
        """Vertical marks: bends of a polyline section (grey, dotted) and tie-lines of crossing sections."""
        s = self.section
        ztop = max(q[3] for q in s.samples)
        y0, y1 = self._pt(0, s.zbottom).y(), self._pt(0, ztop).y()
        fm = p.fontMetrics()
        if self.show_bends:
            p.setPen(QPen(QColor(120, 120, 120), 1, Qt.PenStyle.DotLine))
            for u in s.bends:
                x = self._pt(u, 0).x()
                p.drawLine(QPointF(x, y0), QPointF(x, y1))
            p.setPen(QColor(120, 120, 120))
            for u in s.bends:
                p.drawText(QPointF(self._pt(u, 0).x() + 3, y0 - 4), tr("bend"))
        if self.show_ties:
            for u, label, _xy in self.ties:
                x = self._pt(u, 0).x()
                p.setPen(QPen(QColor(*TIE_COLOR), 1.6, Qt.PenStyle.DashLine))
                p.drawLine(QPointF(x, y0), QPointF(x, y1))
                p.setPen(QColor(*TIE_COLOR))
                p.drawText(QPointF(x + 3, y1 + fm.height()), label)

    def _draw_inset(self, p, width, fg):
        """A small plan view of the trace (bends, crossings) in the corner: where the section runs."""
        s = self.section
        if len(s.trace) < 2:
            return
        bx, by, bw, bh = width - 112.0, 24.0, 100.0, 76.0
        xs = [q[0] for q in s.trace] + [t[2][0] for t in self.ties]
        ys = [q[1] for q in s.trace] + [t[2][1] for t in self.ties]
        dx, dy = max(max(xs) - min(xs), 1e-9), max(max(ys) - min(ys), 1e-9)
        k = min((bw - 12) / dx, (bh - 12) / dy)
        cx, cy = (max(xs) + min(xs)) / 2.0, (max(ys) + min(ys)) / 2.0

        def pt(x, y):
            return QPointF(bx + bw / 2.0 + (x - cx) * k, by + bh / 2.0 - (y - cy) * k)

        p.setPen(QPen(fg, 0.8))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(QRectF(bx, by, bw, bh))
        p.setPen(QPen(QColor(*s.color), 2))
        p.drawPolyline(QPolygonF([pt(q[0], q[1]) for q in s.trace]))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(*TIE_COLOR))
        for _u, _label, (x, y) in self.ties:
            p.drawEllipse(pt(x, y), 3.0, 3.0)
        p.setBrush(fg)
        p.drawEllipse(pt(s.trace[0][0], s.trace[0][1]), 3.0, 3.0)            # the start (u = 0)
        p.setPen(fg)
        p.drawText(QPointF(bx + 4, by + 12), "N ↑")

    def _axes(self, p, height, fg):
        s = self.section
        p.setFont(QFont("Sans", 8))
        p.setPen(fg)
        x0 = self._pt(0, 0).x()
        ymax_px = height - 22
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

    def render_section(self, p, width, height):
        """Draws the whole section (fitted, light colours) on any painter - a printer, SVG or PDF device."""
        saved = (self.scale, list(self.off), self.dark, self.bg)
        try:
            self.dark = False
            self.bg = QColor(255, 255, 255)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.fillRect(QRectF(0, 0, width, height), self.bg)
            if self.section is None or not self.section.samples:
                return False
            self._fit(width, height)
            self._draw(p, width, height, QColor(30, 30, 30), live=False)
            return True
        finally:
            self.scale, self.off, self.dark, self.bg = saved[0], saved[1], saved[2], saved[3]

    def export_svg(self, path, width=1200):
        """Writes the section as an SVG drawing (vector). Returns False when there is no section."""
        w, h = int(width), max(200, int(width * max(self.height(), 1) / max(self.width(), 1)))
        gen = QSvgGenerator()
        gen.setFileName(path)
        gen.setSize(QSize(w, h))
        gen.setViewBox(QRectF(0, 0, w, h))
        gen.setTitle(self.section.name if self.section else "Section")
        gen.setDescription("Implicit Modeller section")
        p = QPainter(gen)
        try:
            return self.render_section(p, w, h)
        finally:
            p.end()

    def export_pdf(self, path, width=1200):
        """Writes the section as a one page PDF (vector), page size = the drawing at 96 dpi."""
        w, h = int(width), max(200, int(width * max(self.height(), 1) / max(self.width(), 1)))
        pdf = QPdfWriter(path)
        pdf.setResolution(96)
        pdf.setPageSize(QPageSize(QSizeF(w * 25.4 / 96.0, h * 25.4 / 96.0), QPageSize.Unit.Millimeter))
        pdf.setPageMargins(QMarginsF(0, 0, 0, 0))
        p = QPainter(pdf)
        try:
            return self.render_section(p, w, h)
        finally:
            p.end()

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

    @staticmethod
    def _event_pos(e):
        return e.position() if hasattr(e, "position") else QPointF(e.pos())

    def to_section(self, pos):
        """(u, z) of a widget position - the inverse of the drawing transform (None before the first fit)."""
        if self.section is None or not self.section.samples:
            return None
        if self.scale is None:
            self._fit()
        u = (pos.x() - self.off[0]) / self.scale
        z = (self.off[1] - pos.y()) / (self.scale * self.vexag)
        return min(max(u, 0.0), self.section.length), z

    def set_mode(self, mode):
        """'off', 'point' or 'line'; the draft of an unfinished line is dropped."""
        self.mode = mode if mode in ("off", "point", "line") else "off"
        self.draft = []
        self.setCursor(Qt.CursorShape.CrossCursor if self.mode != "off" else Qt.CursorShape.ArrowCursor)
        self.update()

    def finish_line(self):
        """Hands the draft over as a finished control line (at least one vertex); returns how many vertices."""
        pts, self.draft = self.draft, []
        self.update()
        if pts:
            self.lineFinished.emit(pts)
        return len(pts)

    def undo_vertex(self):
        if self.draft:
            self.draft.pop()
            self.update()

    def keyPressEvent(self, e):
        key = e.key()
        if self.mode == "line" and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.finish_line()
        elif self.mode == "line" and key == Qt.Key.Key_Escape:
            self.draft = []
            self.update()
        elif self.mode == "line" and key == Qt.Key.Key_Backspace:
            self.undo_vertex()
        else:
            super().keyPressEvent(e)

    def mousePressEvent(self, e):
        self._last = self._press = self._event_pos(e)
        self.setFocus()

    def mouseMoveEvent(self, e):
        if self._last is None or self.scale is None:
            return
        pos = self._event_pos(e)
        self.off[0] += pos.x() - self._last.x()
        self.off[1] += pos.y() - self._last.y()
        self._last = pos
        self.update()

    def mouseReleaseEvent(self, e):
        pos = self._event_pos(e)
        press, self._last, self._press = self._press, None, None
        if self.mode == "off" or press is None:
            return
        # a click (no drag): the pan above would have moved the view, so only an unmoved press counts
        if abs(pos.x() - press.x()) > self.CLICK_PIXELS or abs(pos.y() - press.y()) > self.CLICK_PIXELS:
            return
        if e.button() == Qt.MouseButton.RightButton:
            if self.mode == "line":
                self.finish_line()
            return
        uz = self.to_section(pos)
        if uz is None:
            return
        if self.mode == "point":
            self.pointPicked.emit(uz[0], uz[1])
        else:
            self.draft.append(uz)
            self.update()

    def mouseDoubleClickEvent(self, e):
        if self.mode == "line":
            if len(self.draft) > 1 and self.draft[-1] == self.draft[-2]:
                self.draft.pop()                      # the first click of the double click added the same vertex
            self.finish_line()
            return
        if self.mode == "point":
            return
        self.scale = None
        self.update()

    def resizeEvent(self, e):
        self.scale = None
        super().resizeEvent(e)


SERIES_COLORS = ((55, 126, 184), (228, 26, 28), (77, 175, 74), (152, 78, 163), (255, 127, 0), (166, 86, 40))


class ChartCanvas(_Themed):
    """Histogram, scatter plot with a trend line, line charts (variogram, cumulative curve, grade-tonnage with a
    second axis) and box plots."""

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

    def set_lines(self, series, xlabel, ylabel, title="", vlines=(), y2label=None):
        """series: [{'points': [(x, y)], 'label': str, 'style': 'line' | 'dots', 'axis': 1 | 2}];
        vlines: [(x, label)] vertical marker lines (cut-offs); y2label names the right axis (series with axis 2)."""
        self.mode, self.data = "lines", (series, xlabel, ylabel, title, list(vlines), y2label)
        self.update()

    def set_boxes(self, boxes, ylabel, title=""):
        """boxes: [(label, stats.boxplot_stats dict)] - one box per label."""
        self.mode, self.data = "box", (boxes, ylabel, title)
        self.update()

    # ------------------------------------------------------------ extents per mode
    def _extent(self):
        """(xmin, xmax, ymin, ymax, xlabel, ylabel, title) of the current chart, or None when there is nothing to draw."""
        if self.mode == "hist":
            edges, counts, xlabel, title = self.data
            if len(edges) < 2 or not counts:
                return None
            xmin, xmax = edges[0], edges[-1]
            return xmin, (xmax if xmax > xmin else xmin + 1.0), 0, max(max(counts), 1) * 1.05, xlabel, tr("count"), title
        if self.mode == "scatter":
            xs, ys, _fit, xlabel, ylabel = self.data
            if not xs or not ys:
                return None
            xmin, xmax, ymin, ymax = min(xs), max(xs), min(ys), max(ys)
            if xmax == xmin:
                xmax += 1
            if ymax == ymin:
                ymax += 1
            pad = 0.03 * (ymax - ymin)
            return xmin, xmax, ymin - pad, ymax + pad, xlabel, ylabel, ""
        if self.mode == "lines":
            series, xlabel, ylabel, title, vlines, _y2 = self.data
            pts = [p for sr in series if sr.get("axis", 1) == 1 for p in sr["points"]]
            allx = [p[0] for sr in series for p in sr["points"]] + [v[0] for v in vlines]
            if not pts:                                       # only second axis series: use them for the left scale
                pts = [p for sr in series for p in sr["points"]]
            if not pts or not allx:
                return None
            ys = [p[1] for p in pts]
            xmin, xmax = min(allx), max(allx)
            ymin, ymax = min(0.0, min(ys)), max(ys)
            if xmax == xmin:
                xmax += 1
            if ymax == ymin:
                ymax += 1
            return xmin, xmax, ymin, ymax + 0.05 * (ymax - ymin), xlabel, ylabel, title
        boxes, ylabel, title = self.data
        if not boxes:
            return None
        lo = min(min([b["whisker_low"]] + b["outliers"]) for _, b in boxes)
        hi = max(max([b["whisker_high"]] + b["outliers"]) for _, b in boxes)
        if hi == lo:
            hi += 1
        pad = 0.05 * (hi - lo)
        return 0.0, float(len(boxes)), lo - pad, hi + pad, "", ylabel, title

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), self.bg)
        p.setPen(self.fg)
        ext = self._extent() if self.mode is not None else None
        if self.mode is None or ext is None:
            if self.mode is None:
                p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter,
                           tr("Choose a table and fields in the Charts section to create a chart."))
            p.end()
            return
        xmin, xmax, ymin, ymax, xlabel, ylabel, title = ext
        y2 = self.mode == "lines" and any(sr.get("axis", 1) == 2 for sr in self.data[0])
        L, R, T, B = 64, (58 if y2 else 16), 30, 46
        rect = QRectF(L, T, max(10, self.width() - L - R), max(10, self.height() - T - B))

        def X(v):
            return rect.left() + (v - xmin) / (xmax - xmin) * rect.width()

        def Y(v):
            return rect.bottom() - (v - ymin) / (ymax - ymin) * rect.height()

        p.setFont(QFont("Sans", 8))
        if self.mode != "box":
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
            edges, counts = self.data[0], self.data[1]
            p.setBrush(QColor(55, 126, 184, 200))
            p.setPen(QPen(self.fg, 0.8))
            for i, c in enumerate(counts):
                p.drawRect(QRectF(X(edges[i]), Y(c), X(edges[i + 1]) - X(edges[i]), rect.bottom() - Y(c)))
        elif self.mode == "scatter":
            xs, ys, fit = self.data[0], self.data[1], self.data[2]
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(228, 26, 28, 130))
            stride = max(1, len(xs) // 20000)      # draw at most ~20,000 points (performance)
            for x, y in zip(xs[::stride], ys[::stride], strict=False):
                p.drawEllipse(QPointF(X(x), Y(y)), 2.6, 2.6)
            if fit:
                slope, icpt, r2 = fit
                p.setPen(QPen(QColor(20, 20, 20) if not self.dark else QColor(255, 255, 0), 2))
                p.drawLine(QPointF(X(xmin), Y(slope * xmin + icpt)), QPointF(X(xmax), Y(slope * xmax + icpt)))
                p.setPen(self.fg)
                p.drawText(QPointF(L + 8, T + 16), "y = %s·x + %s   R² = %.3f" % (fmt_num(slope), fmt_num(icpt), r2))
        elif self.mode == "lines":
            self._draw_lines(p, rect, X, Y, (xmin, xmax))
        else:
            self._draw_boxes(p, rect, X, Y)
        p.end()

    def _draw_lines(self, p, rect, X, Y, xrange):
        series, _xl, _yl, _title, vlines, y2label = self.data
        two = [pt[1] for sr in series if sr.get("axis", 1) == 2 for pt in sr["points"]]
        y2min, y2max = (min(0.0, min(two)), max(two)) if two else (0.0, 1.0)
        if y2max == y2min:
            y2max += 1.0

        def Y2(v):
            return rect.bottom() - (v - y2min) / (y2max - y2min) * rect.height()

        if two:
            p.setPen(self.fg)
            for t in nice_ticks(y2min, y2max, 6):
                p.drawText(QPointF(rect.right() + 4, Y2(t) + 4), fmt_num(t))
            p.save()
            p.translate(self.width() - 6, rect.center().y() + 20)
            p.rotate(-90)
            p.drawText(QPointF(0, 0), y2label or "")
            p.restore()
        for x, label in vlines:
            if xrange[0] <= x <= xrange[1]:
                p.setPen(QPen(QColor(120, 120, 120), 1, Qt.PenStyle.DashLine))
                p.drawLine(QPointF(X(x), rect.top()), QPointF(X(x), rect.bottom()))
                p.setPen(self.fg)
                p.drawText(QPointF(X(x) + 3, rect.top() + 12), label)
        ly = rect.top() + 14
        for k, sr in enumerate(series):
            col = QColor(*SERIES_COLORS[k % len(SERIES_COLORS)])
            fy = Y2 if sr.get("axis", 1) == 2 else Y
            pts = sr["points"]
            if sr.get("style", "line") == "dots":
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(col)
                for x, y in pts:
                    p.drawEllipse(QPointF(X(x), fy(y)), 3.2, 3.2)
            else:
                p.setPen(QPen(col, 2))
                for a, b in zip(pts, pts[1:], strict=False):
                    p.drawLine(QPointF(X(a[0]), fy(a[1])), QPointF(X(b[0]), fy(b[1])))
            if sr.get("label"):
                p.setPen(QPen(col, 2))
                p.drawLine(QPointF(rect.left() + 8, ly - 4), QPointF(rect.left() + 26, ly - 4))
                p.setPen(self.fg)
                p.drawText(QPointF(rect.left() + 30, ly), sr["label"])
                ly += 14

    def _draw_boxes(self, p, rect, X, Y):
        boxes = self.data[0]
        n = len(boxes)
        half = min(0.3, 0.3 * 8 / max(1, n) + 0.1)
        for i, (label, b) in enumerate(boxes):
            cx = i + 0.5
            col = QColor(*SERIES_COLORS[i % len(SERIES_COLORS)])
            p.setPen(QPen(self.fg, 1.2))
            p.drawLine(QPointF(X(cx), Y(b["whisker_low"])), QPointF(X(cx), Y(b["q1"])))
            p.drawLine(QPointF(X(cx), Y(b["q3"])), QPointF(X(cx), Y(b["whisker_high"])))
            for w in (b["whisker_low"], b["whisker_high"]):
                p.drawLine(QPointF(X(cx - half / 2), Y(w)), QPointF(X(cx + half / 2), Y(w)))
            p.setBrush(QColor(col.red(), col.green(), col.blue(), 150))
            p.drawRect(QRectF(X(cx - half), Y(b["q3"]), X(cx + half) - X(cx - half), max(1.0, Y(b["q1"]) - Y(b["q3"]))))
            p.setPen(QPen(self.fg, 2.4))
            p.drawLine(QPointF(X(cx - half), Y(b["median"])), QPointF(X(cx + half), Y(b["median"])))
            p.setBrush(self.fg)
            p.drawEllipse(QPointF(X(cx), Y(b["mean"])), 3.0, 3.0)           # the mean
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(col.red(), col.green(), col.blue(), 200))
            for o in b["outliers"][:200]:
                p.drawEllipse(QPointF(X(cx), Y(o)), 2.4, 2.4)
            p.setPen(self.fg)
            p.drawText(QPointF(X(cx) - 3.0 * len(label), rect.bottom() + 15), label[:14])
            p.drawText(QPointF(X(cx) - 3.0 * len(str(b["count"])) - 6, rect.bottom() + 28), "n=%d" % b["count"])
