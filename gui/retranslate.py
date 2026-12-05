"""Switches the texts of an already built window to the active language.

The first time a widget is seen its English text / tooltip is stored in a dynamic property; every later call
translates from that stored text, so switching back and forth never loses the original."""
from qgis.PyQt.QtWidgets import QAbstractButton, QComboBox, QGroupBox, QLabel, QTabWidget, QWidget

from ..core.i18n import tr
from .accordion import _Header
from .combo_i18n import retranslate_combo
from .widgets import FieldCombo, LayerCombo

SKIP = "i18n_skip"          # set on widgets whose text is produced dynamically (updated by their own code)


def mark_dynamic(widget):
    widget.setProperty(SKIP, True)
    return widget


def _english(widget, prop, current):
    en = widget.property(prop)
    if en is None:
        en = current
        widget.setProperty(prop, en)
    return en


def retranslate_widgets(root):
    for w in root.findChildren(QWidget):
        tip = w.toolTip()
        if tip or w.property("_en_tip") is not None:
            w.setToolTip(tr(_english(w, "_en_tip", tip)))
        if w.property(SKIP):
            continue
        if isinstance(w, _Header):
            w.update()                                  # paints tr(title) itself
        elif isinstance(w, (LayerCombo, FieldCombo)):
            w.refresh()                                 # placeholder rows
        elif isinstance(w, QComboBox):
            retranslate_combo(w)
        elif isinstance(w, QLabel):
            text = w.text()
            if text or w.property("_en") is not None:
                w.setText(tr(_english(w, "_en", text)))
        elif isinstance(w, QAbstractButton):
            text = w.text()
            if text or w.property("_en") is not None:
                w.setText(tr(_english(w, "_en", text)))
        elif isinstance(w, QGroupBox):
            w.setTitle(tr(_english(w, "_en", w.title())))
        elif isinstance(w, QTabWidget):
            names = w.property("_en_tabs")
            if names is None:
                names = [w.tabText(i) for i in range(w.count())]
                w.setProperty("_en_tabs", names)
            for i, name in enumerate(names[:w.count()]):
                w.setTabText(i, tr(name))
