"""2D sections, advanced (mixed into the main window): sections along a chosen line of drillholes, cuts of geological
bodies and grade shells in the 2D view, tie-lines where sections cross, and the export of a section to SVG / PDF and
as layers to the QGIS map."""
import os

from qgis.core import QgsFeature, QgsGeometry, QgsMessageLog, QgsProject, QgsVectorLayer
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
                                 QLabel, QListWidget, QListWidgetItem, QWidget)

from ..core import accel, sectionlayers
from ..core import section as sectionlib
from ..core.i18n import tr, tr_msg
from .combo_i18n import fill_combo
from .flow_layout import FlowLayout
from .common import LOG_TAG, UserError, file_errors, guard, lvl, make_spin

BODY_GROUPS = ("model", "lithology", "gradeshell", "wireframe", "fault")
HOLE_ORDERS = (("Order of ticking", "selection"), ("Nearest chain", "nearest"), ("Along the main direction", "axis"))
MAX_BODY_CACHE = 64


class SectionMapDialog(QDialog):
    """Where to place the unfolded section in the QGIS map and what to include."""

    def __init__(self, origin, vexag, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Add Section to the QGIS Map"))
        f = QFormLayout(self)
        f.addRow(QLabel(tr("The section is drawn in the map as layers (distance along the trace as X, elevation as Y) "
                           "beside your data. The plan layers (trace, crossings) stay in the real coordinates.")))
        self.x = make_spin(-1e12, 1e12, origin[0], 1, 100.0)
        self.y = make_spin(-1e12, 1e12, origin[1], 1, 100.0)
        self.vexag = make_spin(0.1, 50.0, vexag, 1, 0.5)
        self.bodies = QCheckBox(tr("Geological bodies and shells"))
        self.holes = QCheckBox(tr("Drillholes"))
        self.blocks = QCheckBox(tr("Block model"))
        for chk in (self.bodies, self.holes):
            chk.setChecked(True)
        f.addRow(tr("Place at X"), self.x)
        f.addRow(tr("Place at Y"), self.y)
        f.addRow(tr("Vertical exaggeration"), self.vexag)
        f.addRow(self.bodies)
        f.addRow(self.holes)
        f.addRow(self.blocks)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        f.addRow(box)


class SectionToolsMixin:
    """Expects `sections`, `view2d`, `viewer`, `drill`, `list2d`, `buffer_spin`, `msg`, `_btn`, `_reg`."""

    # ------------------------------------------------------------ section along a line of holes
    def _page_section_from_holes(self):
        w = QWidget()
        f = QFormLayout(w)
        self.hole_list = QListWidget()
        self.hole_list.setMinimumHeight(110)
        self.hole_list.setToolTip("Tick the holes the section should run through")
        self.hole_list.itemChanged.connect(self._hole_ticked)
        self.hole_order = self._reg("section.holeorder", QComboBox())
        fill_combo(self.hole_order, [(label, key) for label, key in HOLE_ORDERS])
        self._hole_ticks = []
        f.addRow(QLabel("A section (also a bent one) through a chosen line of drillholes: tick the holes, or take them "
                        "from the selection in the QGIS map, and choose how they are joined."))
        f.addRow(self.hole_list)
        f.addRow("Join the holes", self.hole_order)
        row = QHBoxLayout()
        row.addWidget(self._btn("From QGIS Selection", self.on_holes_from_selection,
                                "Ticks the holes that are selected in the Collar layer"))
        row.addWidget(self._btn("Clear Ticks", self.on_holes_clear))
        f.addRow(row)
        f.addRow(self._btn("Create Section from Holes", self.on_section_from_holes,
                           "The trace runs through the ticked collars; the section bends at every hole"))
        return w

    def _holes_refresh(self):
        if not hasattr(self, "hole_list"):
            return
        keep = set(self._hole_ticks)
        self.hole_list.blockSignals(True)
        self.hole_list.clear()
        if self.drill is not None:
            for hid in sorted(self.drill.collars, key=str):
                it = QListWidgetItem(str(hid))
                it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                it.setCheckState(Qt.CheckState.Checked if str(hid) in keep else Qt.CheckState.Unchecked)
                self.hole_list.addItem(it)
        self.hole_list.blockSignals(False)
        self._hole_ticks = [h for h in self._hole_ticks if self.drill is not None and h in {str(k) for k in self.drill.collars}]

    def _hole_ticked(self, item):
        name = item.text()
        if item.checkState() == Qt.CheckState.Checked:
            if name not in self._hole_ticks:
                self._hole_ticks.append(name)
        elif name in self._hole_ticks:
            self._hole_ticks.remove(name)

    @guard
    def on_holes_clear(self):
        self._hole_ticks = []
        self.hole_list.blockSignals(True)
        for i in range(self.hole_list.count()):
            self.hole_list.item(i).setCheckState(Qt.CheckState.Unchecked)
        self.hole_list.blockSignals(False)

    @guard
    def on_holes_from_selection(self):
        layer = self.collar_layer.layer()
        field = self.c_id.field_name()
        if layer is None or not field or not hasattr(layer, "selectedFeatures"):
            raise UserError("Select the Collar table and its HoleID field first (Drillholes).")
        ids = [str(feat[field]) for feat in layer.selectedFeatures()]
        if not ids:
            raise UserError("No holes are selected in the Collar layer - select them in the QGIS map first.")
        known = {self.hole_list.item(i).text(): self.hole_list.item(i) for i in range(self.hole_list.count())}
        missing = [h for h in ids if h not in known]
        if len(missing) == len(ids):
            raise UserError("The selected holes are not loaded - press Get Data first.")
        for hid in ids:
            if hid in known:
                known[hid].setCheckState(Qt.CheckState.Checked)
        self.msg("%d holes ticked from the QGIS selection." % (len(ids) - len(missing)), "Success")

    @guard
    def on_section_from_holes(self):
        d = self._require_drill()
        names = {str(k): k for k in d.collars}
        ids = [names[h] for h in self._hole_ticks if h in names]
        try:
            pts = sectionlib.trace_through_holes(d.collars, ids, self.hole_order.currentData() or "selection")
        except ValueError as exc:
            raise UserError(str(exc)) from exc
        self._register_section(pts)

    # ------------------------------------------------------------ cuts of bodies and tie-lines for the 2D view
    def _section_toolbar(self):
        row = FlowLayout()
        self.chk_bodies = self._reg("section.bodies", QCheckBox("Bodies / shells"))
        self.chk_bends = self._reg("section.bends", QCheckBox("Bends"))
        self.chk_ties = self._reg("section.ties", QCheckBox("Tie-lines"))
        self.chk_inset = self._reg("section.inset", QCheckBox("Plan inset"))
        for chk, tip in ((self.chk_bodies, "Intersections of the geological bodies and grade shells with the section as "
                                           "closed coloured polygons (the objects ticked in the 3D list)"),
                         (self.chk_bends, "Dotted vertical lines where a polyline section bends"),
                         (self.chk_ties, "Vertical marks where other sections cross this one"),
                         (self.chk_inset, "A small plan view of the section trace in the corner")):
            chk.setChecked(True)
            chk.setToolTip(tip)
            chk.toggled.connect(lambda _=False: self._refresh_2d())
            row.addWidget(chk)
        row.addWidget(self._btn("SVG...", lambda: self.on_export_section_vector("svg"),
                                "Saves the section as an SVG drawing (vector)"))
        row.addWidget(self._btn("PDF...", lambda: self.on_export_section_vector("pdf"),
                                "Saves the section as a PDF page (vector)"))
        row.addWidget(self._btn("To QGIS Map...", self.on_section_to_map,
                                "Adds the section as layers (bodies, drillholes, topography, tie-lines, trace) to the "
                                "QGIS map window"))
        self._body_cache = {}
        return row

    def _section_bodies(self, sec):
        """[(name, rgb, fills, lines)] - cuts of the visible bodies / shells in the scene by the section."""
        out = []
        for o in self.viewer.objects:
            if not (o.visible and o.tris and o.group in BODY_GROUPS):
                continue
            key = (tuple(sec.trace), o.uid, len(o.verts), len(o.tris))
            if key not in self._body_cache:
                if len(self._body_cache) >= MAX_BODY_CACHE:
                    self._body_cache.clear()
                try:
                    self._body_cache[key] = sectionlib.mesh_section(sec, o.verts, o.tris)
                except ValueError as exc:
                    self._body_cache[key] = {"fills": [], "lines": []}
                    self.msg("%s: %s" % (o.name, exc), "Warning")
            cut = self._body_cache[key]
            if cut["fills"] or cut["lines"]:
                out.append((o.name, o.color, cut["fills"], cut["lines"]))
        return out

    def _section_ties(self, sec):
        """[(u, label, (x, y))] where the other sections cross this one."""
        out = []
        for other, _obj in self.sections:
            if other is sec:
                continue
            for ua, ub, x, y in sectionlib.section_crossings(sec, other):
                out.append((ua, tr_msg("× %s @ %s m" % (other.name, "%.1f" % ub)), (x, y)))
        return out

    def _apply_2d_options(self):
        v = self.view2d
        v.show_bends = self.chk_bends.isChecked()
        v.show_ties = self.chk_ties.isChecked()
        v.show_inset = self.chk_inset.isChecked()

    # ------------------------------------------------------------ export
    @guard
    def on_export_section_vector(self, kind, sec=None):
        sec = sec or self._current_section()
        if sec is None:
            raise UserError("There is no section to export - create one first.")
        self._show_in_2d(sec)
        label, ext = ("SVG", "svg") if kind == "svg" else ("PDF", "pdf")
        path, _ = QFileDialog.getSaveFileName(self, tr("Export " + label), self._start_path("%s.%s" % (sec.name, ext)),
                                              "%s (*.%s)" % (label, ext))
        if not path:
            return
        if not os.path.splitext(path)[1]:
            path += "." + ext
        with file_errors():
            ok = self.view2d.export_svg(path) if kind == "svg" else self.view2d.export_pdf(path)
        if not ok:
            raise UserError("There is no section to export - create one first.")
        self.msg("Exported: " + path, "Success")

    def _show_in_2d(self, sec):
        """Makes `sec` the section shown in the 2D view (the exports draw what the view shows)."""
        for i in range(self.list2d.count()):
            if self.list2d.item(i).data(Qt.ItemDataRole.UserRole) == sec.name:
                self.list2d.setCurrentRow(i)
                break
        self._refresh_2d()

    @guard
    def on_section_to_map(self, sec=None):
        sec = sec or self._current_section()
        if sec is None:
            raise UserError("There is no section to export - create one first.")
        self._show_in_2d(sec)
        b = self.viewer.scene_bounds()
        origin = (b[1] + 0.1 * max(b[1] - b[0], 1.0), b[2]) if b else (0.0, 0.0)
        dlg = SectionMapDialog(origin, self.view2d.vexag, self)
        if not dlg.exec():
            return
        vexag = dlg.vexag.value()
        profile = sec.drill_profile(self.plot_segs, self.buffer_spin.value()) if dlg.holes.isChecked() and self.plot_segs else []
        bodies = self._section_bodies(sec) if dlg.bodies.isChecked() else []
        blocks = self._bm_rects_for(sec)[:5000] if dlg.blocks.isChecked() else []
        ties = self._section_ties(sec)
        try:
            layers = sectionlayers.profile_layers(sec, profile, bodies, [(u, lab) for u, lab, _ in ties], sec.bends,
                                                  vexag, (dlg.x.value(), dlg.y.value()), blocks)
            plan = sectionlayers.plan_layers(sec, [(x, y, lab) for _u, lab, (x, y) in ties])
        except ValueError as exc:
            raise UserError(str(exc)) from exc
        for note in accel.pop_notes():
            QgsMessageLog.logMessage(note, LOG_TAG, lvl("Warning"))
        n = self._add_section_layers(sec, layers, plan)
        self.msg("Section '%s' added to the QGIS map: %d layers in the group '%s' (placed at X %.1f, Y %.1f). The layers "
                 "are temporary - right-click a layer > Make Permanent to save them." % (
                     sec.name, n, sec.name, dlg.x.value(), dlg.y.value()), "Success")

    def _add_section_layers(self, sec, layers, plan):
        """Creates the memory layers and puts them in a group of the layer tree; returns how many were added."""
        crs = QgsProject.instance().crs()
        authid = crs.authid() if crs.isValid() else ""
        uri_crs = ("crs=" + authid + "&") if authid else ""
        fields = "field=name:string(120)&field=kind:string(20)&field=color:string(10)&field=length:double"
        specs = [("Polygon", "%s - bodies" % sec.name, layers["polygons"]),
                 ("LineString", "%s - lines" % sec.name, layers["lines"]),
                 ("LineString", "%s - trace (plan)" % sec.name, [plan["line"]]),
                 ("Point", "%s - crossings (plan)" % sec.name, plan["points"])]
        group = QgsProject.instance().layerTreeRoot().insertGroup(0, sec.name)
        added, styled = 0, True
        for geom, name, feats in specs:
            if not feats:
                continue
            layer = QgsVectorLayer("%s?%s%s" % (geom, uri_crs, fields), name, "memory")
            if not layer.isValid():
                raise UserError("The QGIS layer could not be created.")
            out = []
            for wkt, attrs in feats:
                f = QgsFeature(layer.fields())
                f.setGeometry(QgsGeometry.fromWkt(wkt))
                f.setAttributes([attrs.get("name", ""), attrs.get("kind", ""), attrs.get("color", "#000000"),
                                 float(attrs.get("length", 0.0))])
                out.append(f)
            layer.dataProvider().addFeatures(out)
            layer.updateExtents()
            styled = self._style_section_layer(layer, geom) and styled
            QgsProject.instance().addMapLayer(layer, False)
            group.addLayer(layer)
            added += 1
        if not styled:
            self.msg("The section layers were added without colours (styling failed); the 'color' field holds them.",
                     "Warning")
        try:
            self.iface.mapCanvas().refresh()
        except Exception as exc:  # noqa: BLE001 - a canvas refresh problem must not undo the export
            self.msg("The map canvas could not be refreshed: %s" % exc, "Warning")
        return added

    @staticmethod
    def _style_section_layer(layer, geom):
        """Colours from the 'color' field (data-defined), transparency by kind. False when the styling API failed."""
        try:
            from qgis.core import QgsFillSymbol, QgsLineSymbol, QgsMarkerSymbol, QgsProperty, QgsSymbolLayer
            if geom == "Polygon":
                symbol = QgsFillSymbol.createSimple({"outline_color": "70,70,70", "outline_width": "0.15"})
                symbol.symbolLayer(0).setDataDefinedProperty(
                    QgsSymbolLayer.Property.FillColor, QgsProperty.fromExpression(
                        "set_color_part(\"color\", 'alpha', CASE WHEN \"kind\" = 'section' THEN 35 "
                        "WHEN \"kind\" = 'body' THEN 150 ELSE 200 END)"))
            elif geom == "LineString":
                symbol = QgsLineSymbol.createSimple({"line_width": "0.5"})
                sl = symbol.symbolLayer(0)
                sl.setDataDefinedProperty(QgsSymbolLayer.Property.StrokeColor, QgsProperty.fromField("color"))
                sl.setDataDefinedProperty(QgsSymbolLayer.Property.StrokeWidth, QgsProperty.fromExpression(
                    "CASE WHEN \"kind\" = 'drillhole' THEN 1.2 WHEN \"kind\" = 'topography' THEN 0.7 "
                    "WHEN \"kind\" = 'trace' THEN 0.9 ELSE 0.35 END"))
            else:
                symbol = QgsMarkerSymbol.createSimple({"size": "3"})
                symbol.symbolLayer(0).setDataDefinedProperty(QgsSymbolLayer.Property.FillColor,
                                                             QgsProperty.fromField("color"))
            layer.renderer().setSymbol(symbol)
            return True
        except Exception:  # noqa: BLE001 - styling uses API details that differ between QGIS versions
            return False
