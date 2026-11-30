"""Skládací (rolovací) nabídky z obyčejných tlačítek – nahrazují QToolBox.

Důvod: QToolBox uvnitř vnořených rozložení a posuvníků se chová nespolehlivě; tady je každá sekce
tlačítko s ikonou + obsah, který se jen zobrazí/skryje. Funguje i vnořeně.
"""
from qgis.PyQt.QtCore import QSize, Qt
from qgis.PyQt.QtWidgets import QPushButton, QSizePolicy, QVBoxLayout, QWidget

from .icons import icon_for_title

_STYLE_TOP = """
QPushButton { text-align: left; padding: 6px 8px; border: none; border-top: 1px solid #8a8a8a;
              background: transparent; font-size: 10pt; }
QPushButton:hover { background: rgba(120, 160, 220, 40); }
QPushButton:checked { font-weight: bold; background: rgba(120, 160, 220, 60); }
"""
_STYLE_SUB = """
QPushButton { text-align: left; padding: 4px 8px 4px 22px; border: none; border-top: 1px solid #b0b0b0;
              background: transparent; }
QPushButton:hover { background: rgba(120, 160, 220, 40); }
QPushButton:checked { font-weight: bold; background: rgba(120, 160, 220, 50); }
"""


class Accordion(QWidget):
    """addItem(widget, title) jako QToolBox; sub=True = odsazené podsekce bez ikon."""

    def __init__(self, exclusive=True, sub=False, parent=None):
        super().__init__(parent)
        self._exclusive = exclusive
        self._sub = sub
        self._sections = []          # [(button, body, title)]
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self._layout = lay

    def addItem(self, widget, title):
        btn = QPushButton()
        btn.setCheckable(True)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        btn.setStyleSheet(_STYLE_SUB if self._sub else _STYLE_TOP)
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
        self._retitle(idx)
        btn.toggled.connect(lambda on, i=idx: self._toggled(i, on))
        if idx == 0 and not self._sub:
            btn.setChecked(True)          # první sekce hlavní nabídky je rozbalená
        return idx

    def _retitle(self, i):
        btn, body, title = self._sections[i]
        btn.setText(("▾  " if btn.isChecked() else "▸  ") + title)

    def _toggled(self, i, on):
        btn, body, _ = self._sections[i]
        body.setVisible(on)
        self._retitle(i)
        if on and self._exclusive:
            for j, (other, _, _) in enumerate(self._sections):
                if j != i and other.isChecked():
                    other.setChecked(False)

    def setCurrentIndex(self, i):
        if 0 <= i < len(self._sections):
            self._sections[i][0].setChecked(True)

    def currentIndex(self):
        for i, (btn, _, _) in enumerate(self._sections):
            if btn.isChecked():
                return i
        return -1
