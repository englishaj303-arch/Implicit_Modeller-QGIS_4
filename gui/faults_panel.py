"""Faults (mixed into the main window): fault surfaces from DXF / mesh files, imported wireframes or map traces with a
dip, listed youngest first, saved in the QGIS project, shown in the 3D view (and the 2D sections) and used by the
implicit model to split the space into tectonic blocks."""
import os

from qgis.core import QgsProject
from qgis.PyQt.QtWidgets import (QCheckBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QInputDialog, QLabel,
                                 QListWidget)

from ..core import faults as faultlib
from ..core import meshio
from ..core.i18n import tr, tr_msg
from .common import UserError, guard, make_spin
from .retranslate import mark_dynamic
from .viewer3d import SceneObject
from .widgets import LayerCombo

PROJECT_SCOPE = "implicit_modeller"
PROJECT_KEY = "faults"
GROUP = "fault"
NEW_DIP, NEW_DIPDIR = 60.0, 90.0       # a new trace fault; its offset starts as unknown
FAULT_COLORS = ((200, 30, 30), (120, 40, 160), (30, 90, 200), (180, 110, 0))


class FaultsMixin:
    """Expects `viewer`, `drill`, `topo`, `_btn`, `_reg`, `_layer_row`, `_xy_transform_for`, `_run`, `msg`."""

    def _page_faults(self):
        self.faults = []
        self._fault_lock = False
        box = QGroupBox("Faults and Tectonic Blocks")
        f = QFormLayout(box)
        self.ft_use = self._reg("fault.use", QCheckBox("Use faults in the model"))
        self.ft_use.setToolTip("Geological Model, Lithology Body and Assign Geology are computed in tectonic blocks. "
                               "Grade Shells and the grade estimation are not affected.")
        f.addRow(self.ft_use)
        f.addRow(QLabel("Youngest fault first:"))
        self.ft_list = QListWidget()
        self.ft_list.setMaximumHeight(110)
        self.ft_list.currentRowChanged.connect(lambda _=0: self._fault_selected())
        f.addRow(self.ft_list)
        row = QHBoxLayout()
        row.addWidget(self._btn("Up", lambda: self._fault_move(-1), "Makes the fault younger"))
        row.addWidget(self._btn("Down", lambda: self._fault_move(1), "Makes the fault older"))
        row.addWidget(self._btn("Remove", self.on_fault_remove))
        f.addRow(row)
        self.ft_dip = make_spin(1.0, 90.0, NEW_DIP, 1, 5.0)
        self.ft_dipdir = make_spin(0.0, 360.0, NEW_DIPDIR, 1, 5.0)
        self.ft_dipdir.setToolTip("Approximate dip azimuth of a trace: it selects the side the fault dips to")
        self.ft_throw = make_spin(-1e6, 1e6, 0.0, 2, 1.0)
        self.ft_throw.setToolTip("Vertical offset of the hanging wall: positive = down (normal), negative = reverse")
        self.ft_slip = make_spin(-1e6, 1e6, 0.0, 2, 1.0)
        self.ft_slip.setToolTip("Horizontal offset along the strike: positive = right lateral")
        self.ft_unknown = QCheckBox("Offset unknown (independent blocks)")
        self.ft_unknown.setToolTip("The two sides are interpolated only from their own data")
        for label, wdg in (("Dip", self.ft_dip), ("Dip direction", self.ft_dipdir), ("Throw", self.ft_throw),
                           ("Strike slip", self.ft_slip)):
            f.addRow(label, wdg)
        f.addRow(self.ft_unknown)
        for spin in (self.ft_dip, self.ft_dipdir, self.ft_throw, self.ft_slip):
            spin.valueChanged.connect(lambda _=0: self._fault_edited())
        self.ft_unknown.toggled.connect(lambda _=False: self._fault_edited())
        self.ft_layer = self._reg("fault.layer", LayerCombo(allow_none=True, prefer="fault"))
        f.addRow("Trace layer", self._layer_row(self.ft_layer, "vector"))
        f.addRow(self._btn("Add from Trace Layer", self.on_fault_add_trace,
                           "Every line (or every selected line) becomes a fault; then select it and set its dip "
                           "and offset"))
        f.addRow(self._btn("Add from Surface File...", self.on_fault_add_file, "DXF 3DFACE / mesh, OBJ, STL or PLY"))
        f.addRow(self._btn("Add from 3D Wireframe...", self.on_fault_add_wireframe))
        self.ft_info = mark_dynamic(QLabel(""))
        self.ft_info.setWordWrap(True)
        f.addRow(self.ft_info)
        return box

    # ------------------------------------------------------------ list
    def _fault_text(self, fault):
        if not fault["offset_known"]:
            return "%s  (%s)" % (fault["name"], tr("offset unknown"))
        return tr_msg("%s  (throw %g, strike slip %g)" % (fault["name"], fault["throw"], fault["strike_slip"]))

    def _faults_refresh(self, select=None):
        row = self.ft_list.currentRow() if select is None else select
        self._fault_lock = True
        self.ft_list.clear()
        for fault in self.faults:
            self.ft_list.addItem(self._fault_text(fault))
        if self.faults:
            self.ft_list.setCurrentRow(max(0, min(row, len(self.faults) - 1)))
        self._fault_lock = False
        self._fault_selected()
        self.ft_info.setText(tr_msg("%d faults" % len(self.faults)))

    def _fault_current(self):
        row = self.ft_list.currentRow()
        return self.faults[row] if 0 <= row < len(self.faults) else None

    def _fault_enable(self, fault):
        """The fields edit the selected fault; dip and direction of a surface come from its geometry."""
        for wdg in (self.ft_throw, self.ft_slip, self.ft_unknown):
            wdg.setEnabled(fault is not None)
        for wdg in (self.ft_dip, self.ft_dipdir):
            wdg.setEnabled(fault is not None and fault["kind"] == "trace")
        offset = fault is not None and fault["offset_known"]
        self.ft_throw.setEnabled(offset)
        self.ft_slip.setEnabled(offset)

    def _fault_selected(self):
        fault = self._fault_current()
        if not self._fault_lock:
            self._fault_enable(fault)
        if self._fault_lock or fault is None:
            return
        self._fault_lock = True
        self.ft_dip.setValue(fault["dip"])
        self.ft_dipdir.setValue(fault["dipdir"])
        self.ft_throw.setValue(fault["throw"])
        self.ft_slip.setValue(fault["strike_slip"])
        self.ft_unknown.setChecked(not fault["offset_known"])
        self._fault_lock = False

    def _fault_edited(self):
        fault = self._fault_current()
        if self._fault_lock or fault is None:
            return
        fault.update(throw=self.ft_throw.value(), strike_slip=self.ft_slip.value(),
                     offset_known=not self.ft_unknown.isChecked())
        if fault["kind"] == "trace":            # dip and direction of a surface come from its geometry
            fault.update(dip=self.ft_dip.value(), dipdir=self.ft_dipdir.value() % 360.0)
        self.ft_list.currentItem().setText(self._fault_text(fault))
        self._fault_enable(fault)
        self._faults_changed(refresh=False)

    def _faults_changed(self, refresh=True, store=True):
        if refresh:
            self._faults_refresh()
        if store:
            QgsProject.instance().writeEntry(PROJECT_SCOPE, PROJECT_KEY, faultlib.dumps(self.faults))
        shown = any(o.group == GROUP for o in self.viewer.objects)
        if shown or self.faults:
            self._faults_scene()
        self.ft_info.setText(tr_msg("%d faults" % len(self.faults)))

    def _faults_load(self):
        res = QgsProject.instance().readEntry(PROJECT_SCOPE, PROJECT_KEY, "")
        text = res[0] if isinstance(res, tuple) and res else ""
        self.faults = faultlib.loads(text if isinstance(text, str) else "")
        self._faults_changed(store=False)

    def _on_project_read_faults(self, *_):
        self._faults_load()

    def _fault_move(self, step):
        row = self.ft_list.currentRow()
        other = row + step
        if 0 <= row < len(self.faults) and 0 <= other < len(self.faults):
            self.faults[row], self.faults[other] = self.faults[other], self.faults[row]
            self._faults_refresh(select=other)
            self._faults_changed(refresh=False)

    @guard
    def on_fault_remove(self):
        row = self.ft_list.currentRow()
        if not 0 <= row < len(self.faults):
            raise UserError("Select a fault in the list.")
        del self.faults[row]
        self._faults_changed()

    # ------------------------------------------------------------ adding
    def _fault_add(self, name, kind, points, triangles=None):
        if len(self.faults) >= faultlib.MAX_FAULTS:
            raise UserError("At most %d faults can be used." % faultlib.MAX_FAULTS)
        try:
            fault = faultlib.make_fault(name, kind, points, triangles, NEW_DIP, NEW_DIPDIR, offset_known=False)
            geometry = faultlib.Fault(fault)
        except ValueError as exc:
            raise UserError(str(exc)) from exc
        if kind == "surface":
            fault["dip"] = geometry.dip
        self.faults.append(fault)
        self._faults_refresh(select=len(self.faults) - 1)
        self._faults_changed(refresh=False)

    def _trace_height(self):
        if self.topo is not None:
            return self.topo.height_at
        if self.drill is not None and self.drill.collars:
            top = max(c[2] for c in self.drill.collars.values())
            return lambda x, y: top
        raise UserError("A 2D trace needs elevations: generate the topography or run Get Data first.")

    @guard
    def on_fault_add_trace(self):
        layer = self.ft_layer.layer()
        if layer is None:
            raise UserError("Select a line layer with the fault traces.")
        features = list(layer.selectedFeatures()) or list(layer.getFeatures())
        transform = self._xy_transform_for(layer)
        added = 0
        for feature in features:
            geometry = feature.geometry()
            if geometry is None or geometry.isNull():
                continue
            for number, part in enumerate(geometry.asGeometryCollection()):
                points = []
                for v in part.vertices():
                    xy = transform(v.x(), v.y()) if transform else (v.x(), v.y())
                    if xy is None:
                        continue
                    z = v.z() if v.is3D() else self._trace_height()(*xy)
                    points.append((xy[0], xy[1], z))
                if len(points) >= 2:
                    name = "%s %s%s" % (layer.name(), feature.id(), ".%d" % (number + 1) if number else "")
                    self._fault_add(name, "trace", points)
                    added += 1
        if not added:
            raise UserError("The layer has no line with at least two points.")
        self.msg("%d faults added from %s." % (added, layer.name()), "Success")

    @guard
    def on_fault_add_file(self):
        path, _ = QFileDialog.getOpenFileName(self, tr("Fault surface"), self._start_dir(),
                                              "Mesh (*.dxf *.obj *.stl *.ply)")
        if not path:
            return

        def work(progress, cancelled):
            return meshio.read_mesh(path, progress, cancelled)

        def done(res):
            if not res.triangles:
                raise UserError("The file has no triangles. A fault drawn as a polyline needs a line layer and a dip.")
            self._fault_add(os.path.splitext(os.path.basename(path))[0], "surface", res.vertices, res.triangles)

        self._run("Importing wireframe", work, done)

    @guard
    def on_fault_add_wireframe(self):
        meshes = {o.name: o for o in self.viewer.objects if o.group == "wireframe" and o.tris}
        if not meshes:
            raise UserError("There is no imported wireframe with triangles (Wireframing > External Wireframe).")
        name, ok = QInputDialog.getItem(self, tr("Fault surface"), tr("Wireframe"), sorted(meshes), 0, False)
        if ok and name in meshes:
            self._fault_add(name, "surface", meshes[name].verts, meshes[name].tris)

    # ------------------------------------------------------------ 3D and the model
    def _faults_scene(self):
        """One object per fault; the sections cut them like the bodies, so their traces show up there."""
        self.viewer.remove_group(GROUP)
        for i, data in enumerate(self.faults):
            try:
                fault = faultlib.Fault(data)
            except ValueError as exc:
                self.msg(str(exc), "Warning")
                continue
            low, high = self._fault_depths(data)
            verts, tris = faultlib.extruded(fault, low, high)
            self._add_object(SceneObject(data["name"], GROUP, verts, tris, color=FAULT_COLORS[i % len(FAULT_COLORS)],
                                         opacity=0.45), fit=False)
        self._refresh_lists()

    def _fault_depths(self, data):
        """(length below, above) the trace for the drawing: to the bottom of the drillholes and a little above."""
        zs = [p[2] for p in data["points"]]
        if self.drill is not None and self.drill.trajectories:
            bottom, top = self.drill.bounds()[4:6]
        else:
            size = max(abs(data["points"][-1][0] - data["points"][0][0]),
                       abs(data["points"][-1][1] - data["points"][0][1]))
            bottom, top = min(zs) - 0.5 * size, max(zs)
        pad = 0.1 * max(top - bottom, 1.0)
        return max(min(zs) - bottom, 0.0) + pad, max(top - max(zs), 0.0) + pad

    def _model_faults(self):
        """The faults for a model (a copy) or None; checks their geometry before the calculation starts."""
        if not self.ft_use.isChecked() or not self.faults:
            return None
        try:
            faultlib.FaultSet(self.faults)
        except ValueError as exc:
            raise UserError(str(exc)) from exc
        self.msg("The model uses %d faults." % len(self.faults), "Info")
        return [dict(f) for f in self.faults]
