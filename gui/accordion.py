"""Collapsible menus built from plain buttons (replacement for QToolBox).

Each section is a header button (icon + title, drawn like the original plugin: a line with a diagonal step on
the right) and a body that is simply shown/hidden. Works when nested and inside scroll areas.
"""
from qgis.PyQt.QtCore import QRect, QSize, Qt
from qgis.PyQt.QtGui import QColor, QFont, QPainter, QPalette, QPen
from qgis.PyQt.QtWidgets import QPushButton, QSizePolicy, QVBoxLayout, QWidget

from ..core.i18n import tr
from .icons import icon_for_title


class _Header(QPushButton):
    def __init__(self, sub, parent=None):
        super().__init__(parent)
        self._sub = sub
        self._title = ""
        self.setCheckable(True)
        self.setFlat(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(30 if sub else 38)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def set_title(self, title):
        self._title = title
        self.update()

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        pal = self.palette()
        if self.isChecked() or self.underMouse():
            hl = QColor(120, 160, 220, 55 if self.isChecked() else 35)
            p.fillRect(self.rect(), hl)
        line = pal.color(QPalette.ColorRole.Mid)
        x0 = 22 if self._sub else 4
        xd = int(w * 0.80)
        step = 10
        p.setPen(QPen(line, 1.6))
        p.drawLine(x0, 1, xd, 1)
        p.drawLine(xd, 1, xd + step, 1 + step)
        p.drawLine(xd + step, 1 + step, w, 1 + step)
        x = x0 + 6
        if not self._sub and not self.icon().isNull():
            self.icon().paint(p, QRect(x, (h - 24) // 2 + 2, 24, 24))
            x += 24 + 8
        font = QFont(self.font())
        font.setBold(self.isChecked())
        p.setFont(font)
        p.setPen(pal.color(QPalette.ColorRole.ButtonText))
        arrow = "\u25be " if self.isChecked() else "\u25b8 "
        p.drawText(QRect(x, 2, max(10, xd - x), h - 2), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                   arrow + tr(self._title))
        p.end()


class Accordion(QWidget):
    """addItem(widget, title) like QToolBox; sub=True = indented sub-sections without icons."""

    def __init__(self, exclusive=True, sub=False, parent=None):
        super().__init__(parent)
        self._exclusive = exclusive
        self._sub = sub
        self._sections = []          # [(button, body, title)]
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self._layout = lay

    def bodies(self):
        """The body widgets of the sections, open or closed."""
        return [body for _button, body, _title in self._sections]

    def addItem(self, widget, title):
        btn = _Header(self._sub)
        btn.set_title(title)
        if not self._sub:
            btn.setIcon(icon_for_title(title))
            btn.setIconSize(QSize(24, 24))
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(10 if self._sub else 4, 4, 4, 6)
        bl.addWidget(widget)
        body.setVisible(False)
        self._layout.addWidget(btn)
        self._layout.addWidget(body)
        idx = len(self._sections)
        self._sections.append((btn, body, title))
        btn.toggled.connect(lambda on, i=idx: self._toggled(i, on))
        if idx == 0 and not self._sub:
            btn.setChecked(True)          # the first section of the main menu starts expanded
        return idx

    def _toggled(self, i, on):
        btn, body, _ = self._sections[i]
        body.setVisible(on)
        btn.update()
        if on and self._exclusive:
            for j, (other, _, _) in enumerate(self._sections):
                if j != i and other.isChecked():
                    other.setChecked(False)
