"""Structural data (mixed into the main window): bedding orientations from oriented core (a table with hole id and
depth) and from surface outcrops (a point layer or a table), used by the implicit model so that surfaces follow the
measured dip."""
from qgis.core import QgsMessageLog
from qgis.PyQt.QtWidgets import QCheckBox, QComboBox, QFormLayout, QGroupBox, QLabel

from ..core import structural
from ..core.i18n import tr, tr_msg
from .combo_i18n import fill_combo
from .common import LOG_TAG, UserError, guard, lvl, make_spin
from .retranslate import mark_dynamic
from .viewer3d import SceneObject
from .widgets import FieldCombo, LayerCombo

GROUP = "structure"
CORE_COLOR, OUTCROP_COLOR = (200, 40, 160), (40, 160, 90)
DISC_SIZE = 0.015                       # disc radius relative to the extent of the measurements and holes
CONVENTIONS = (("Azimuth = dip direction", structural.DIP_DIRECTION),
               ("Azimuth = strike (right-hand rule)", structural.STRIKE_RHR))
WEIGHTS = (("Soft", 0.1), ("Normal", 1.0), ("Strict", 10.0))
SKIP_TEXT = {"hole": "unknown hole", "depth": "depth outside the hole", "angle": "missing or invalid angle",
             "position": "no position or elevation"}


class StructuralMixin:
    """Expects `drill`, `topo`, `viewer`, `_read`, `_btn`, `_reg`, `_field`, `_layer_row`, `msg`."""

    def _page_structures(self):
        box = QGroupBox("Structural Data (bedding)")
        f = QFormLayout(box)
        self.st_use = self._reg("struct.use", QCheckBox("Use structural data in the model"))
        self.st_use.setToolTip("Measured bedding planes make the surfaces of Geological Model, Lithology Body and "
                               "Assign Geology follow the dip. The units are assumed to be conformable; Grade Shells "
                               "are not affected.")
        f.addRow(self.st_use)
        self.st_convention = self._reg("struct.convention", QComboBox())
        fill_combo(self.st_convention, list(CONVENTIONS))
        self.st_convention.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.st_convention.setMinimumContentsLength(8)            # the long items must not widen the left panel
        self.st_declination = self._reg("struct.declination", make_spin(-180.0, 180.0, 0.0, 2, 0.5))
        self.st_declination.setToolTip("Added to every azimuth: magnetic declination and grid convergence")
        self.st_weight = self._reg("struct.weight", QComboBox())
        fill_combo(self.st_weight, list(WEIGHTS))
        self.st_weight.setCurrentIndex(1)
        f.addRow("Angles", self.st_convention)
        f.addRow("Declination", self.st_declination)
        f.addRow("Dip influence", self.st_weight)

        f.addRow(QLabel("Oriented core (table)"))
        self.st_core = self._reg("struct.core.layer", LayerCombo(allow_none=True, prefer="orient"))
        f.addRow("Layer", self._layer_row(self.st_core))
        self.st_core_fields = []
        for key, label, role in (("hole", "HoleID", "holeid"), ("depth", "Depth", "depth"),
                                 ("az", "Azimuth", "sazimuth"), ("dip", "Dip", "sdip")):
            combo = self._reg("struct.core." + key, FieldCombo(self.st_core, role))
            self.st_core_fields.append((label, combo))
            f.addRow(label, combo)

        f.addRow(QLabel("Outcrops (points or table)"))
        self.st_out = self._reg("struct.out.layer", LayerCombo(allow_none=True, prefer="outcrop"))
        f.addRow("Layer", self._layer_row(self.st_out))
        self.st_out_fields = []
        for key, label, role in (("x", "X", "x"), ("y", "Y", "y"), ("z", "Z", "z"), ("az", "Azimuth", "sazimuth"),
                                 ("dip", "Dip", "sdip")):
            combo = self._reg("struct.out." + key, FieldCombo(self.st_out, role, geometry=key in ("x", "y", "z")))
            self.st_out_fields.append((label, combo))
            f.addRow(label, combo)
        self.st_topo_z = self._reg("struct.out.topoz", QCheckBox("Elevation from the topography"))
        self.st_topo_z.setToolTip("Ignores the Z field and drapes the outcrops on the generated topography")
        f.addRow(self.st_topo_z)
        self.st_info = mark_dynamic(QLabel(""))
        self.st_info.setWordWrap(True)
        f.addRow(self.st_info)
        f.addRow(self._btn("Show Measurements in 3D", self.on_show_structures,
                           "Reads the layers and draws every measured plane as a disc, to check the angle convention"))
        return box

    # ------------------------------------------------------------ reading
    def _read_structures(self):
        """[structural.Measurement] from the selected layers; reports the skipped rows."""
        core, out = self.st_core.layer(), self.st_out.layer()
        if core is None and out is None:
            raise UserError("Structural data: select the oriented core table or the outcrop layer.")
        convention, declination = self.st_convention.currentData(), self.st_declination.value()
        self._check_convention(convention, core, out)
        found, skipped = [], {}
        if core is not None:
            if self.drill is None or not self.drill.trajectories:
                raise UserError("Oriented core needs the drillholes: run Get Data first.")
            names = [self._field(c, "Oriented core %s" % label) for label, c in self.st_core_fields]
            part, bad = structural.from_core(self._read(core, names), self.drill.trajectories, convention, declination)
            found += part
            skipped.update(bad)
        if out is not None:
            use_topo = self.st_topo_z.isChecked()
            if use_topo and self.topo is None:
                raise UserError("Elevation from the topography: run Generate Topography first.")
            names = [None if label == "Z" and use_topo else self._field(c, "Outcrop %s" % label)
                     for label, c in self.st_out_fields]
            rows = self._read(out, [n for n in names if n is not None], xy=(0, 1))
            if use_topo:
                rows = [(r[0], r[1], None) + tuple(r[2:]) for r in rows]
            height = self.topo.height_at if self.topo is not None else None
            part, bad = structural.from_outcrops(rows, convention, declination, height)
            found += part
            for key, n in bad.items():
                skipped[key] = skipped.get(key, 0) + n
        if skipped:
            text = tr_msg("Structural data: %d rows skipped." % sum(skipped.values()))
            text += " " + ", ".join("%s: %d" % (tr(SKIP_TEXT[k]), n) for k, n in sorted(skipped.items()))
            QgsMessageLog.logMessage(text, LOG_TAG, lvl("Warning"))
            self.msg(text, "Warning")
        self.st_info.setText(tr_msg("%d measurements read, %d rows skipped." % (len(found), sum(skipped.values()))))
        if not found:
            raise UserError("Structural data: no valid measurement was found (see the field selection and the log).")
        return found

    def _check_convention(self, convention, core, out):
        """Warns when the name of an azimuth field says the other convention (every plane would be turned by 90)."""
        for layer, fields in ((core, self.st_core_fields), (out, self.st_out_fields)):
            name = (dict(fields)["Azimuth"].field_name() or "").lower() if layer is not None else ""
            wrong = "strike" if convention == structural.DIP_DIRECTION else "dir"
            if wrong in name:
                text = "The field %s does not match the angle convention - check the Angles setting." % name
                self.msg(text, "Warning")

    def _structures(self, bounds):
        """(measurements for a model of these bounds or None, weight)."""
        weight = self.st_weight.currentData() or 1.0
        if not self.st_use.isChecked():
            return None, weight
        used, outside, thinned = structural.select(self._read_structures(), bounds, structural.MAX_MODEL)
        if outside or thinned:
            self.msg("Structural data: %d measurements far from the drillholes are ignored, %d thinned out."
                     % (outside, thinned), "Warning")
        if used:
            self.msg("The model uses %d structural measurements." % len(used), "Info")
        return used or None, weight

    @guard
    def on_show_structures(self):
        found = self._read_structures()
        points = [m.point for m in found]
        if self.drill is not None and self.drill.trajectories:
            b = self.drill.bounds()
            points += [(b[0], b[2], b[4]), (b[1], b[3], b[5])]
        extent = max(max(p[a] for p in points) - min(p[a] for p in points) for a in range(3))
        radius = DISC_SIZE * (extent or 100.0)
        self.viewer.remove_group(GROUP)
        for name, color, part in (("Oriented core", CORE_COLOR, [m for m in found if m.source]),
                                  ("Outcrop measurements", OUTCROP_COLOR, [m for m in found if not m.source])):
            verts, tris = [], []
            for m in part:
                v, t = structural.disc(m, radius)
                tris += [tuple(i + len(verts) for i in tri) for tri in t]
                verts += v
            if tris:
                self._add_object(SceneObject(name, GROUP, verts, tris, color=color), fit=False)
        self._refresh_lists()
        self.viewer.fit()
        self.tabs.setCurrentIndex(0)
