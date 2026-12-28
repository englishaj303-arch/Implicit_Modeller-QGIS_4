"""Contact types of the chronology (mixed into the main window): conformable, erosion surface, vein, intrusion."""
import json

from qgis.core import QgsProject
from qgis.PyQt.QtWidgets import QComboBox, QFormLayout, QLabel, QWidget

from ..core import contacts
from ..core.i18n import tr, tr_msg
from .combo_i18n import fill_combo
from .common import make_spin
from .retranslate import mark_dynamic

PROJECT_SCOPE = "implicit_modeller"
PROJECT_KEY = "contact_types"
TYPE_ITEMS = (("Conformable", contacts.CONFORMABLE), ("Erosional (base is an erosion surface)", contacts.EROSIONAL),
              ("Vein (hanging wall + footwall)", contacts.VEIN), ("Intrusion (irregular body)", contacts.INTRUSION))
SUMMARY = ((contacts.EROSIONAL, "erosion below"), (contacts.VEIN, "veins"), (contacts.INTRUSION, "intrusions"))


class ChronologyMixin:
    """Expects `chrono`, `_reg`."""

    def _page_contacts(self):
        self.unit_types = {}                    # unit -> contact type; conformable units are not listed
        self._type_lock = False
        page = QWidget()
        f = QFormLayout(page)
        f.setContentsMargins(0, 0, 0, 0)
        self.ct_type = QComboBox()
        fill_combo(self.ct_type, list(TYPE_ITEMS))
        self.ct_type.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.ct_type.setMinimumContentsLength(10)
        self.ct_type.setToolTip("Contact type of the unit selected in the chronology")
        self.ct_type.currentIndexChanged.connect(lambda _=0: self._contact_edited())
        f.addRow("Contact type", self.ct_type)
        self.ct_extension = self._reg("model.veinext", make_spin(0.0, 1e6, 0.0, 1, 5.0))
        self.ct_extension.setToolTip("How far a vein reaches beyond its outermost intercepts, in metres; 0 = from the "
                                     "hole spacing")
        f.addRow("Vein extension", self.ct_extension)
        self.ct_info = mark_dynamic(QLabel(""))
        self.ct_info.setWordWrap(True)
        f.addRow(self.ct_info)
        self.chrono.currentRowChanged.connect(lambda _=0: self._contact_selected())
        return page

    def _order(self):
        return [self.chrono.item(i).text() for i in range(self.chrono.count())]

    def _contact_selected(self):
        item = self.chrono.currentItem()
        self.ct_type.setEnabled(item is not None)
        kind = self.unit_types.get(item.text(), contacts.CONFORMABLE) if item is not None else contacts.CONFORMABLE
        self._type_lock = True
        self.ct_type.setCurrentIndex([value for _, value in TYPE_ITEMS].index(kind))
        self._type_lock = False

    def _contact_edited(self):
        item = self.chrono.currentItem()
        if self._type_lock or item is None:
            return
        kind = self.ct_type.currentData()
        if kind == contacts.CONFORMABLE:
            self.unit_types.pop(item.text(), None)
        else:
            self.unit_types[item.text()] = kind
        QgsProject.instance().writeEntry(PROJECT_SCOPE, PROJECT_KEY, json.dumps(self.unit_types, ensure_ascii=False))
        self._contacts_info()

    def _contacts_info(self):
        parts = []
        for kind, title in SUMMARY:
            names = [u for u in self._order() if self.unit_types.get(u) == kind]
            if names:
                parts.append("%s: %s" % (tr(title), ", ".join(names)))
        self.ct_info.setText("; ".join(parts) if parts else tr("All contacts are conformable."))

    def _contacts_refresh(self):
        """After the chronology, the language or the stored types changed."""
        self._contact_selected()
        self._contacts_info()

    def _set_unit_types(self, data):
        self.unit_types = contacts.clean_types(data)
        self._contacts_refresh()

    def _contacts_load(self, *_):
        res = QgsProject.instance().readEntry(PROJECT_SCOPE, PROJECT_KEY, "")
        text = res[0] if isinstance(res, tuple) and res else ""
        try:
            data = json.loads(text) if isinstance(text, str) and text else {}
        except ValueError:
            data = {}
        self._set_unit_types(data)

    def _contact_model(self, order):
        """The contact types when the chronology needs core/contacts.py, otherwise None (all conformable)."""
        if contacts.is_plain(order, self.unit_types):
            return None
        types = dict(self.unit_types)
        self.msg(tr_msg("Contact types in use: %s" % self.ct_info.text()), "Info")
        return types
