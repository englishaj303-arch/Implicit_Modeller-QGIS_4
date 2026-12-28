"""The left side of the window: a narrow column of cards and, beside it, a slide-out panel with the settings of the
selected card. The panel takes the width that its content needs; clicking the open card closes it."""
from qgis.PyQt.QtCore import QSize, Qt, QTimer, QVariantAnimation
from qgis.PyQt.QtGui import QFont, QFontMetrics
from qgis.PyQt.QtWidgets import (QComboBox, QFormLayout, QFrame, QHBoxLayout, QLabel, QScrollArea, QStackedWidget,
                                 QVBoxLayout, QWidget)

from ..core.i18n import tr
from .accordion import Accordion, _Header
from .icons import icon_for_title

MIN_PANEL, MAX_PANEL = 300, 620     # width of the slide-out panel
VIEW_MINIMUM = 420                  # what the views keep on a small window
UNLIMITED = 16777215
SLIDE_MS = 160


def fit_to_panel(page):
    """Long texts wrap, long combo items do not widen the page and long form rows go under their label."""
    for label in _children(page, QLabel):
        if len(label.text()) > 30 or not label.text():
            label.setWordWrap(True)
    for combo in _children(page, QComboBox):
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(12)
    for form in _children(page, QFormLayout):
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)


def _children(page, kind):
    found = page.findChildren(kind)
    return found if isinstance(found, list) else []


def content_width(page):
    """Width that a page needs, counting every collapsible sub-section (also the closed ones), so that opening one
    does not move the panel."""
    for child in _children(page, QWidget):
        child.ensurePolished()      # fonts and styles of pages that were never shown count too

    def need(widget):
        least, wanted, fixed = widget.minimumSizeHint().width(), widget.sizeHint().width(), widget.minimumWidth()
        if not all(isinstance(v, int) for v in (least, wanted, fixed)):
            return MIN_PANEL
        return max(least, min(wanted, MAX_PANEL), fixed)

    width = need(page)
    inner = page.findChildren(Accordion)
    if isinstance(inner, list):
        for accordion in inner:
            for body in accordion.bodies():
                width = max(width, need(body) + 8)
    return width


class SidePanel(QWidget):
    """addItem(page, title) like Accordion. attach(splitter) must be called once the splitter holds the panel."""

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self._rail = QWidget()
        self._rail_layout = QVBoxLayout(self._rail)
        self._rail_layout.setContentsMargins(0, 0, 0, 0)
        self._rail_layout.setSpacing(0)
        self._rail_layout.addStretch(1)
        lay.addWidget(self._rail)
        self._stack = QStackedWidget()
        self._stack.setFrameShape(QFrame.Shape.StyledPanel)
        lay.addWidget(self._stack, 1)
        self._cards = []                # [(header button, page, title)]
        self._current = -1
        self._splitter = None
        self._slide = None

    def addItem(self, page, title):
        index = len(self._cards)
        fit_to_panel(page)
        button = _Header(False)
        button.set_title(title)
        button.setIcon(icon_for_title(title))
        button.setIconSize(QSize(24, 24))
        holder = QWidget()
        box = QVBoxLayout(holder)
        box.setContentsMargins(6, 4, 6, 6)
        box.addWidget(page)
        box.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(holder)
        self._stack.addWidget(scroll)
        self._rail_layout.insertWidget(index, button)
        self._cards.append((button, page, title))
        button.clicked.connect(lambda checked=False, i=index: self.toggle(i))
        if index == 0:
            self._current = 0
            button.setChecked(True)
        return index

    def attach(self, splitter):
        self._splitter = splitter
        self.refresh_width()

    # ------------------------------------------------------------ sizes
    def rail_width(self):
        """Room for the longest card title (bold) with its icon and arrow."""
        font = QFont(self.font())
        font.setBold(True)
        metrics = QFontMetrics(font)
        widths = [metrics.horizontalAdvance("\u25be " + tr(title)) for _b, _p, title in self._cards]
        widest = max((w for w in widths if isinstance(w, int)), default=100)
        return max(170, int((widest + 48) / 0.80) + 4)          # the header line ends at 80 % of the width

    def panel_width(self, index=None):
        """The width the panel of a card gets (content, limited so that the views stay usable)."""
        index = self._current if index is None else index
        if index < 0:
            return 0
        wanted = content_width(self._cards[index][1]) + 36         # margins, frame and a vertical scroll bar
        total = self._splitter.width() if self._splitter is not None else 0
        limit = MAX_PANEL
        if isinstance(total, int) and total > 0:
            limit = min(limit, max(MIN_PANEL, total - self.rail_width() - VIEW_MINIMUM))
        return max(MIN_PANEL, min(wanted, limit))

    def current(self):
        return self._current

    def toggle(self, index):
        """Opens the panel of a card, or closes it when the card is already open."""
        self.show_card(-1 if index == self._current else index)

    def show_card(self, index):
        self._current = index
        for i, (button, _page, _title) in enumerate(self._cards):
            button.setChecked(i == index)
            button.update()
        if index >= 0:
            self._stack.setCurrentIndex(index)
        self.refresh_width(animate=True)
        if index >= 0:              # once more when the page has been laid out: only then its sizes are exact
            QTimer.singleShot(SLIDE_MS + 40, lambda: self._current == index and self.refresh_width())

    def refresh_width(self, animate=False):
        """Applies the width of the open card (also after a language change or a content change)."""
        rail = self.rail_width()
        self._rail.setFixedWidth(rail)
        target = rail + self.panel_width()
        if self._slide is not None:
            self._slide.stop()
            self._slide = None
        if animate and self.isVisible() is True:
            self._stack.setVisible(True)
            self.setMinimumWidth(rail)
            self.setMaximumWidth(UNLIMITED)
            slide = QVariantAnimation(self)
            slide.setDuration(SLIDE_MS)
            slide.setStartValue(self.width())
            slide.setEndValue(target)
            slide.valueChanged.connect(self._resize)
            slide.finished.connect(lambda: self._settle(target))
            self._slide = slide
            slide.start()
        else:
            self._settle(target)

    def _resize(self, width):
        if self._splitter is None:
            return
        sizes = self._splitter.sizes()
        if isinstance(sizes, list) and len(sizes) == 2:
            self._splitter.setSizes([int(width), max(1, sum(sizes) - int(width))])

    def _settle(self, width):
        """Final state: a closed panel cannot be dragged open, an open one can be resized by hand."""
        opened = self._current >= 0
        rail = self.rail_width()
        self._stack.setVisible(opened)
        self.setMinimumWidth(rail + MIN_PANEL if opened else rail)
        self.setMaximumWidth(UNLIMITED if opened else rail)
        self._resize(width)

    def sizeHint(self):
        return QSize(self.rail_width() + self.panel_width(), 600)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self._current >= 0:
            self.show_card(-1)
        else:
            super().keyPressEvent(event)
