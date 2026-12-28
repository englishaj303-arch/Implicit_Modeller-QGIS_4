"""Reusable widgets: colour button, layer and field selectors."""
import contextlib
import re

from qgis.core import QgsPointCloudLayer, QgsProject, QgsRasterLayer, QgsVectorLayer
from qgis.gui import QgsColorButton
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import QComboBox

from ..core.i18n import tr

GEOM_X, GEOM_Y, GEOM_Z = "<geometry X>", "<geometry Y>", "<geometry Z>"

HINTS = {
    "holeid": ["holeid", "hole_id", "bhid", "dhid", "drillhole", "hole", "id"],
    "x": ["x", "east", "easting", "xcollar", "xcoord"],
    "y": ["y", "north", "northing", "ycollar", "ycoord"],
    "z": ["z", "elev", "elevation", "rl", "height", "altitude", "zcollar"],
    "dip": ["dip", "inclination", "incl"],
    "azimuth": ["azimuth", "azim", "az", "bearing"],
    "depth": ["depth", "md", "measureddepth", "at"],
    "from": ["from", "depthfrom", "fromm", "start"],
    "to": ["to", "depthto", "tom", "end"],
    "lithology": ["lithology", "lith", "rock", "rocktype", "geology", "unit", "code"],
    "assay": ["gold", "au", "grade", "assay", "value", "cu"],
    "sazimuth": ["dipdirection", "dipdir", "dipazimuth", "strike", "azimuth", "azim", "az"],
    "sdip": ["dip", "dipangle", "inclination", "incl"],
}


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def guess_field(names, role):
    cands = HINTS.get(role, [])
    normed = [(n, _norm(n)) for n in names]
    for c in cands:
        for n, k in normed:
            if k == _norm(c):
                return n
    for c in cands:
        for n, k in normed:
            if len(c) >= 2 and k.startswith(_norm(c)):
                return n
    for c in cands:
        if len(c) >= 3:
            for n, k in normed:
                if _norm(c) in k:
                    return n
    return None


class ColorButton(QgsColorButton):
    """Native QGIS colour button (opens the standard "Select Color" dialog with a drop-down menu)."""

    def __init__(self, color=(0, 0, 255), parent=None):
        super().__init__(parent)
        self.setAllowOpacity(False)
        self.setColorDialogTitle("Select Color")
        self.setMinimumHeight(22)
        self.setColor(QColor(*color))

    def rgb(self):
        c = self.color()
        return (c.red(), c.green(), c.blue())

    def set_color(self, color):
        self.setColor(QColor(color))


_SUFFIX = {"raster": "   [raster / DEM]", "pointcloud": "   [point cloud]"}


def layer_kind(layer):
    if isinstance(layer, QgsVectorLayer):
        return "vector"
    if isinstance(layer, QgsRasterLayer):
        return "raster"
    if isinstance(layer, QgsPointCloudLayer):
        return "pointcloud"
    return None


class LayerCombo(QComboBox):
    """List of layers from the QGIS project by kind: vector (including tables without geometry), raster, pointcloud.

    When there is no suitable layer, the drop-down shows an explanatory row (an empty combo box
    would not open at all)."""

    def __init__(self, allow_none=False, prefer=None, kinds=("vector",), parent=None):
        super().__init__(parent)
        self.allow_none = allow_none
        self.prefer = (prefer,) if isinstance(prefer, str) else tuple(prefer or ())
        self.kinds = tuple(kinds)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(8)
        prj = QgsProject.instance()
        prj.layersAdded.connect(self.refresh)
        prj.layersRemoved.connect(self.refresh)
        self.refresh(emit=False)       # nobody is listening yet during construction

    def disconnect_project(self):
        prj = QgsProject.instance()
        for sig in (prj.layersAdded, prj.layersRemoved):
            with contextlib.suppress(TypeError, RuntimeError):     # already disconnected / destroyed object
                sig.disconnect(self.refresh)

    def refresh(self, *_, emit=True):
        try:
            cur = self.currentData()
        except RuntimeError:            # the C++ object has already been destroyed (after the plugin was unloaded)
            self.disconnect_project()
            return
        self.blockSignals(True)
        self.clear()
        if self.allow_none:
            self.addItem(tr("— none —"), None)
        found = 0
        for lid, lyr in QgsProject.instance().mapLayers().items():
            kind = layer_kind(lyr)
            if kind in self.kinds:
                self.addItem(lyr.name() + tr(_SUFFIX.get(kind, "")), lid)
                found += 1
        if not found:
            wanted = {"vector": "table", "raster": "DEM", "pointcloud": "point cloud"}
            self.addItem(tr("- no suitable layer in the project (%s) -") % " / ".join(tr(wanted[k]) for k in self.kinds), None)
        idx = self.findData(cur) if cur is not None else -1
        if idx < 0 and self.prefer:
            for kw in self.prefer:
                for i in range(self.count()):
                    if self.itemData(i) is not None and kw in self.itemText(i).lower():
                        idx = i
                        break
                if idx >= 0:
                    break
        if idx < 0:
            idx = 0 if self.count() else -1
            if idx == 0 and self.itemData(0) is None and self.count() > 1 and not self.allow_none:
                idx = 1
        self.setCurrentIndex(idx)
        self.blockSignals(False)
        if emit:
            self.currentIndexChanged.emit(self.currentIndex())

    def layer(self):
        lid = self.currentData()
        return QgsProject.instance().mapLayer(lid) if lid else None

    def select_layer(self, layer):
        i = self.findData(layer.id())
        if i >= 0:
            self.setCurrentIndex(i)
            return True
        return False

    def layer_name(self):
        lyr = self.layer()
        return lyr.name() if lyr is not None else ""

    def set_by_name(self, name):
        for i in range(self.count()):
            lid = self.itemData(i)
            lyr = QgsProject.instance().mapLayer(lid) if lid else None
            if lyr is not None and lyr.name() == name:
                self.setCurrentIndex(i)
                return True
        return False


class FieldCombo(QComboBox):
    """Field of the selected vector layer; guesses automatically by name (role) and marks the type (123/abc)."""

    def __init__(self, layer_combo, role, geometry=False, numeric_only=False, parent=None):
        super().__init__(parent)
        self.layer_combo, self.role, self.geometry, self.numeric_only = layer_combo, role, geometry, numeric_only
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(8)
        layer_combo.currentIndexChanged.connect(self.refresh)
        self.refresh()

    def refresh(self, *_):
        keep = self.field_name()
        self.clear()
        lyr = self.layer_combo.layer()
        if not isinstance(lyr, QgsVectorLayer):
            self.addItem(tr("- not used -") if lyr is not None else tr("- select a layer first -"), None)
            return
        names = []
        for f in lyr.fields():
            if self.numeric_only and not f.isNumeric():
                continue
            self.addItem(("123 " if f.isNumeric() else "abc ") + f.name(), f.name())
            names.append(f.name())
        if self.geometry and self.role in ("x", "y", "z"):
            token = {"x": GEOM_X, "y": GEOM_Y, "z": GEOM_Z}[self.role]
            self.addItem(token, token)
        if not self.count():
            self.addItem(tr("- the layer has no suitable fields -"), None)
            return
        pick = keep if keep in names else guess_field(names, self.role)
        if pick:
            self.setCurrentIndex(self.findData(pick))
        elif self.geometry and self.role in ("x", "y", "z"):
            self.setCurrentIndex(self.count() - 1)           # no field with such a name: take the geometry
        elif names:
            self.setCurrentIndex(0)

    def field_name(self):
        return self.currentData()

    def set_by_name(self, name):
        i = self.findData(name)
        if i >= 0:
            self.setCurrentIndex(i)
            return True
        return False
