"""Combo boxes whose items are translated for display while the program logic keeps using the English value.

Every item stores its English text in EN_ROLE; ctext(combo) returns it, so code never depends on the language."""
from qgis.PyQt.QtCore import Qt

from ..core.i18n import tr

EN_ROLE = Qt.ItemDataRole.UserRole.value + 7
RAW_ROLE = EN_ROLE + 1


class Raw(str):
    """A name that comes from the user's data (a column, an attribute, an object): shown as it is, never translated."""


def add_item(combo, english, data=None):
    """Adds an item shown in the active language; its Qt data is `data` (default: the English text)."""
    raw = isinstance(english, Raw)
    combo.addItem(str(english) if raw else tr(english), str(english) if data is None else data)
    combo.setItemData(combo.count() - 1, str(english), EN_ROLE)
    if raw:
        combo.setItemData(combo.count() - 1, True, RAW_ROLE)


def fill_combo(combo, items):
    """Replaces the items. Each item is 'English' or ('English', data)."""
    combo.clear()
    for it in items:
        if isinstance(it, tuple):
            add_item(combo, it[0], it[1])
        else:
            add_item(combo, it)


def ctext(combo):
    """English (canonical) text of the current item - independent of the display language."""
    en = combo.itemData(combo.currentIndex(), EN_ROLE)
    return en if isinstance(en, str) else combo.currentText()


def find_value(combo, value):
    for i in range(combo.count()):
        en = combo.itemData(i, EN_ROLE)
        if (en if isinstance(en, str) else combo.itemText(i)) == value:
            return i
    return -1


def select_value(combo, value):
    i = find_value(combo, value)
    if i >= 0:
        combo.setCurrentIndex(i)
    return i >= 0


def retranslate_combo(combo):
    for i in range(combo.count()):
        en = combo.itemData(i, EN_ROLE)
        if isinstance(en, str) and not combo.itemData(i, RAW_ROLE):
            combo.setItemText(i, tr(en))
