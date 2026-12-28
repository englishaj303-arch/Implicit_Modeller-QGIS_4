"""Switches the texts of an already built window to the active language.

The first time a widget is seen its English text / tooltip is stored in a dynamic property; every later call
translates from that stored text, so switching back and forth never loses the original. A text that the code has
changed since then is taken as the new original."""
from qgis.PyQt.QtWidgets import (QAbstractButton, QComboBox, QGroupBox, QLabel, QLineEdit, QTabWidget,
                                 QWidget)

from ..core.i18n import tr
from .accordion import _Header
from .combo_i18n import retranslate_combo
from .widgets import FieldCombo, LayerCombo

SKIP = "i18n_skip"          # set on widgets whose text is produced dynamically (updated by their own code)


def mark_dynamic(widget):
    widget.setProperty(SKIP, True)
    return widget


def set_text(widget, english):
    """setText for a button / label whose text changes at run time: shown translated, the English text is kept."""
    shown = tr(english)
    widget.setProperty("_en", english)
    widget.setProperty("_en_shown", shown)
    widget.setText(shown)


def _apply(widget, prop, current, setter):
    """Shows the translation of the English original of one text of the widget."""
    english, shown = widget.property(prop), widget.property(prop + "_shown")
    if english is None or (shown is not None and current != shown):
        english = current
        widget.setProperty(prop, english)
    shown = tr(english)
    widget.setProperty(prop + "_shown", shown)
    setter(shown)


def retranslate_widgets(root):
    title = root.windowTitle()
    if title or root.property("_en_title") is not None:
        _apply(root, "_en_title", title, root.setWindowTitle)
    for w in root.findChildren(QWidget):
        tip = w.toolTip()
        if tip or w.property("_en_tip") is not None:
            _apply(w, "_en_tip", tip, w.setToolTip)
        if isinstance(w, QLineEdit):
            hint = w.placeholderText()
            if hint or w.property("_en_hint") is not None:
                _apply(w, "_en_hint", hint, w.setPlaceholderText)
        if w.property(SKIP):
            continue
        if isinstance(w, _Header):
            w.update()                                  # paints tr(title) itself
        elif isinstance(w, (LayerCombo, FieldCombo)):
            w.refresh()                                 # placeholder rows
        elif isinstance(w, QComboBox):
            retranslate_combo(w)
        elif isinstance(w, (QLabel, QAbstractButton)):
            text = w.text()
            if text or w.property("_en") is not None:
                _apply(w, "_en", text, w.setText)
        elif isinstance(w, QGroupBox):
            _apply(w, "_en", w.title(), w.setTitle)
        elif isinstance(w, QTabWidget):
            names = w.property("_en_tabs")
            if names is None:
                names = [w.tabText(i) for i in range(w.count())]
                w.setProperty("_en_tabs", names)
            for i, name in enumerate(names[:w.count()]):
                w.setTabText(i, tr(name))
