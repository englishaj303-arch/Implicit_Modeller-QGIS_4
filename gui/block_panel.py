"""Block Models panel (mixed into the main window): grid definition, geology assignment, grade estimation,
display/filtering, resource summary and CSV export."""
import math

from qgis.core import QgsMessageLog
from qgis.PyQt.QtCore import Qt, QTimer
from qgis.PyQt.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                                 QListWidget, QListWidgetItem, QSlider, QSpinBox, QTableWidgetItem, QWidget)

from ..core import accel
from ..core import block_model as bm
from ..core import estimation, meshquery, modelling
from ..core.anisotropy import Ellipsoid
from ..core.compositing import composite_intervals
from ..core.variogram import Variogram
from ..core.i18n import tr, tr_msg
from ..core.drillholes import DrillholeData
from ..core.util import PALETTE, category_colors, fmt_num, percentile, ramp_color
from .accordion import Accordion
from .combo_i18n import Raw, ctext, fill_combo, find_value
from .common import LOG_TAG, UserError, file_errors, guard, lvl, make_spin
from .retranslate import mark_dynamic
from .viewer3d import SceneObject
from .widgets import FieldCombo

GEO_NONE = "None"
GEO_RBF = "Geological Model (RBF)"
METHODS = ("IDW", "Nearest Neighbour", "Ordinary Kriging")
METHOD_SUFFIX = {"IDW": "", "Nearest Neighbour": "_nn", "Ordinary Kriging": "_ok"}
CLIP_MODES = ("Keep inside mesh", "Remove inside mesh", "Keep below surface", "Keep above surface")
MESH_GROUPS = ("wireframe", "gradeshell", "lithology", "model")
RESERVED = {"active", "lithology", "domain", "domain_fraction", "volume_fraction", "density", "tonnage"}
GRAY = (170, 170, 170)
AUTO_POINTS_LIMIT = 15000
MAX_DISPLAY_BLOCKS = 300000        # above this nothing is drawn (memory / speed guard)
MAX_SOLID_BLOCKS = 100000          # above this solid faces switch to centroids
AXES = ("x", "y", "z")


class BlockModelMixin:
    """Methods of the Block Models section; expects the host window to provide the shared helpers
    (_reg, _btn, _run, msg, _read, _field, _need, viewer, tabs, table, ...)."""

    # ------------------------------------------------------------ state
    def _init_block_state(self):
        self.block_model = None
        self._bm_ext = None             # (x0, y0, z0, Lx, Ly, Lz): fixed extent set by Fit Extent
        self._bm_lock = False
        self._bm_cache = None           # (visible, colors) of the last displayed model, used by the 2D view
        self._bm_timer = QTimer(self)
        self._bm_timer.setSingleShot(True)
        self._bm_timer.setInterval(150)
        self._bm_timer.timeout.connect(self._safe_update_display)

    # ------------------------------------------------------------ UI
    def _page_blocks(self):
        inner = Accordion(exclusive=True, sub=True)
        inner.addItem(self._bm_page_grid(), "Grid Definition")
        inner.addItem(self._bm_page_assign(), "Assign & Clip")
        inner.addItem(self._bm_page_estimate(), "Grade Estimation")
        inner.addItem(self._bm_page_display(), "Display & Filter")
        inner.addItem(self._bm_page_summary(), "Summary & Export")
        return inner

    def _bm_triple(self, key, widgets):
        row = QHBoxLayout()
        for i, w in enumerate(widgets):
            self._reg("%s.%s" % (key, AXES[i]), w)
            row.addWidget(w)
        return row

    def _bm_page_grid(self):
        w = QWidget()
        f = QFormLayout(w)
        self.bm_src = self._reg("bm.extent", QComboBox())
        fill_combo(self.bm_src, ["Drillholes", "Topography", "Geological Model", "Custom"])
        f.addRow("Extent Source", self.bm_src)
        f.addRow(self._btn("Fit Extent", self.on_bm_fit, "Set origin and block counts to cover the chosen extent"))
        self.bm_o = [make_spin(-1e9, 1e9, 0.0, 3, 10.0) for _ in range(3)]
        self.bm_d = [make_spin(0.001, 1e6, v, 3, 1.0) for v in (10.0, 10.0, 5.0)]
        self.bm_n = [QSpinBox() for _ in range(3)]
        for sp in self.bm_n:
            sp.setRange(1, 100000)
            sp.setValue(10)
        f.addRow("Origin (X, Y, Z)", self._bm_triple("bm.o", self.bm_o))
        f.addRow("Block Size (dX, dY, dZ)", self._bm_triple("bm.d", self.bm_d))
        f.addRow("Block Count (nX, nY, nZ)", self._bm_triple("bm.n", self.bm_n))
        self.bm_o[0].setToolTip("Coordinates of the CENTRE of block (0, 0, 0)")
        for ax in range(3):
            self.bm_d[ax].valueChanged.connect(lambda _=0, a=ax: self._bm_size_changed(a))
            self.bm_n[ax].valueChanged.connect(lambda _=0, a=ax: self._bm_count_changed(a))
            self.bm_o[ax].valueChanged.connect(lambda _=0: self._bm_update_info())
        self.bm_info = mark_dynamic(QLabel(""))
        self.bm_info.setWordWrap(True)
        self.bm_info.setTextFormat(Qt.TextFormat.PlainText)
        f.addRow(self.bm_info)
        self.bm_clip = self._reg("bm.clip", QCheckBox("Clip above topography"))
        self.bm_clip.setChecked(True)
        f.addRow(self.bm_clip)
        f.addRow(self._btn("Create Empty Grid", self.on_bm_create))
        self._bm_update_info()
        return w

    def _bm_page_assign(self):
        w = QWidget()
        f = QFormLayout(w)
        self.bm_geo_src = QComboBox()
        fill_combo(self.bm_geo_src, [GEO_NONE, GEO_RBF])
        self.bm_sub = self._reg("bm.sub", QComboBox())
        fill_combo(self.bm_sub, ["1x1x1 (Centroid)", "2x2x2", "3x3x3"])
        self.bm_autorepair = self._reg("bm.autorepair", QCheckBox("Repair meshes before the calculation"))
        self.bm_autorepair.setChecked(True)
        self.bm_autorepair.setToolTip("An open or damaged mesh gives wrong inside / outside results. A repaired copy "
                                      "(holes closed, degenerate triangles removed) is used for the calculation; "
                                      "the mesh in the scene stays as it is. Check Mesh (Wireframing) shows the details.")
        f.addRow(QLabel("Geological domain"))
        f.addRow("Source", self.bm_geo_src)
        f.addRow("Sub-sampling", self.bm_sub)
        f.addRow(self.bm_autorepair)
        f.addRow(self._btn("Assign Geology", self.on_bm_assign_geology,
                           "Lithology from the RBF model, or the domain of a closed mesh (wireframe, shell)"))
        f.addRow(QLabel("Clip blocks by a mesh or surface"))
        self.bm_clip_src = QComboBox()
        self.bm_clip_mode = self._reg("bm.clipmode", QComboBox())
        fill_combo(self.bm_clip_mode, CLIP_MODES)
        f.addRow("Mesh / surface", self.bm_clip_src)
        f.addRow("Mode", self.bm_clip_mode)
        f.addRow(self._btn("Clip Blocks", self.on_bm_clip,
                           "Keeps or removes blocks by a closed mesh (vein, lens, pit) or by the side of a surface. "
                           "Uses the sub-sampling above; partly inside blocks keep their share of the volume."))
        return w

    def _bm_page_estimate(self):
        w = QWidget()
        f = QFormLayout(w)
        self.bm_assay = self._reg("bm.assay", FieldCombo(self.assay_layer, "assay", numeric_only=True))
        self.bm_more = QListWidget()
        self.bm_more.setMaximumHeight(70)
        self.bm_more.setToolTip("Tick more assay fields (other elements): they are estimated with the same settings")
        self.assay_layer.currentIndexChanged.connect(lambda _=0: self._bm_fill_more())
        self.bm_assay.currentIndexChanged.connect(lambda _=0: self._bm_fill_more())
        self.bm_use_comp = self._reg("bm.usecomp", QCheckBox("Use composites (Drillholes > Compositing)"))
        self.bm_cut = self._reg("bm.cut", make_spin(0, 1e12, 10000.0))
        self.bm_cut_mode = self._reg("bm.cutmode", QComboBox())
        fill_combo(self.bm_cut_mode, ["cap", "exclude"])
        self.bm_method = self._reg("bm.method", QComboBox())
        fill_combo(self.bm_method, list(METHODS))
        self.bm_method.currentIndexChanged.connect(lambda _=0: self._bm_method_changed())
        self.bm_power = self._reg("bm.power", make_spin(0.1, 10.0, 2.0, 2, 0.5))
        self.bm_radius = self._reg("bm.radius", make_spin(0.001, 1e9, 50.0, 2, 10.0))
        self.bm_min = self._reg("bm.min", QSpinBox())
        self.bm_min.setRange(1, 1000)
        self.bm_min.setValue(2)
        self.bm_max = self._reg("bm.max", QSpinBox())
        self.bm_max.setRange(1, 1000)
        self.bm_max.setValue(12)
        self.bm_restrict = self._reg("bm.restrict", QCheckBox("Restrict estimation by domain"))
        self.bm_density = self._reg("bm.density", make_spin(0.01, 100.0, 2.7, 3, 0.1))
        f.addRow("Assay Field", self.bm_assay)
        f.addRow("More fields", self.bm_more)
        f.addRow(self.bm_use_comp)
        f.addRow("Top Cut", self.bm_cut)
        f.addRow("Top Cut mode", self.bm_cut_mode)
        f.addRow("Method", self.bm_method)
        f.addRow("IDW Power", self.bm_power)
        f.addRow("Search Radius (major range)", self.bm_radius)
        f.addRow("Min Samples", self.bm_min)
        f.addRow("Max Samples", self.bm_max)
        # search ellipsoid
        self.bm_aniso = self._reg("bm.aniso", QCheckBox("Anisotropic search ellipsoid"))
        self.bm_aniso.setToolTip("The major axis lies in the plane of the vein / lens (strike azimuth, dip); pitch turns it "
                                 "inside that plane (0 = along strike). The ratios shorten the other two axes.")
        self.bm_az = self._reg("bm.az", make_spin(0.0, 360.0, 0.0, 1, 5.0))
        self.bm_dip = self._reg("bm.dip", make_spin(0.0, 90.0, 0.0, 1, 5.0))
        self.bm_pitch = self._reg("bm.pitch", make_spin(-90.0, 90.0, 0.0, 1, 5.0))
        self.bm_rint = self._reg("bm.rint", make_spin(0.01, 10.0, 1.0, 2, 0.1))
        self.bm_rmin = self._reg("bm.rmin", make_spin(0.01, 10.0, 1.0, 2, 0.1))
        self.bm_rint.setToolTip("Intermediate range / major range")
        self.bm_rmin.setToolTip("Minor range (across the plane) / major range")
        f.addRow(self.bm_aniso)
        f.addRow("Strike azimuth", self.bm_az)
        f.addRow("Dip", self.bm_dip)
        f.addRow("Pitch (plunge in plane)", self.bm_pitch)
        f.addRow("Intermediate ratio", self.bm_rint)
        f.addRow("Minor ratio", self.bm_rmin)
        self.bm_aniso.toggled.connect(lambda _=False: self._bm_method_changed())
        # variogram for kriging
        f.addRow(QLabel("Variogram (Ordinary Kriging)"))
        self.bm_vg_kind = self._reg("bm.vgkind", QComboBox())
        fill_combo(self.bm_vg_kind, ["spherical", "exponential", "gaussian"])
        self.bm_vg_nug = self._reg("bm.vgnug", make_spin(0.0, 1e12, 0.0, 4, 0.1))
        self.bm_vg_sill = self._reg("bm.vgsill", make_spin(0.0, 1e12, 1.0, 4, 0.1))
        self.bm_vg_range = self._reg("bm.vgrange", make_spin(0.001, 1e9, 50.0, 2, 10.0))
        f.addRow("Model", self.bm_vg_kind)
        f.addRow("Nugget", self.bm_vg_nug)
        f.addRow("Sill (partial)", self.bm_vg_sill)
        f.addRow("Range", self.bm_vg_range)
        f.addRow(self._btn("Suggest from Data", self.on_vario_suggest,
                           "Computes the experimental variogram of the loaded assays and fills nugget, sill and range "
                           "(a rough start - check it in Charts > Variogram)"))
        f.addRow(self.bm_restrict)
        f.addRow("Default Density (t/m3)", self.bm_density)
        f.addRow(self._btn("Estimate Grade", self.on_bm_estimate,
                           "Runs in the background and can be cancelled"))
        self._bm_method_changed()
        return w

    def _bm_method_changed(self):
        method = ctext(self.bm_method)
        idw, krig = method == "IDW", method == "Ordinary Kriging"
        self.bm_power.setEnabled(idw)
        self.bm_min.setEnabled(method != "Nearest Neighbour")
        self.bm_max.setEnabled(method != "Nearest Neighbour")
        for wdg in (self.bm_vg_kind, self.bm_vg_nug, self.bm_vg_sill, self.bm_vg_range):
            wdg.setEnabled(krig)
        on = self.bm_aniso.isChecked()
        for wdg in (self.bm_az, self.bm_dip, self.bm_pitch, self.bm_rint, self.bm_rmin):
            wdg.setEnabled(on)

    def _bm_fill_more(self):
        """The list of extra numeric assay fields (everything except the id, from, to and the main field)."""
        layer = self.assay_layer.layer()
        keep = {self.bm_more.item(i).text() for i in range(self.bm_more.count())
                if self.bm_more.item(i).checkState() == Qt.CheckState.Checked}
        self.bm_more.clear()
        if layer is None or not hasattr(layer, "fields"):
            return
        skip = {self.a_id.field_name(), self.a_from.field_name(), self.a_to.field_name(), self.bm_assay.field_name()}
        for fld in layer.fields():
            if fld.isNumeric() and fld.name() not in skip:
                it = QListWidgetItem(fld.name())
                it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                it.setCheckState(Qt.CheckState.Checked if fld.name() in keep else Qt.CheckState.Unchecked)
                self.bm_more.addItem(it)

    def _bm_page_display(self):
        w = QWidget()
        f = QFormLayout(w)
        self.bm_color = self._reg("bm.color", QComboBox())
        fill_combo(self.bm_color, ["Active", "Lithology", "Domain"])
        self.bm_active_only = self._reg("bm.activeonly", QCheckBox("Filter Active Only"))
        self.bm_active_only.setChecked(True)
        self.bm_use_cut = self._reg("bm.usecut", QCheckBox("Use grade cut-off (on the Color By attribute)"))
        self.bm_cut_min = self._reg("bm.cutmin", make_spin(-1e9, 1e12, 0.0, 3, 0.5))
        self.bm_cut_max = self._reg("bm.cutmax", make_spin(-1e9, 1e12, 1e6, 3, 0.5))
        self.bm_slice_mode = self._reg("bm.slicemode", QComboBox())
        fill_combo(self.bm_slice_mode, ["All Filtered", "X Slice", "Y Slice", "Z Bench"])
        self.bm_slice = QSlider(Qt.Orientation.Horizontal)
        self.bm_slice.setRange(0, 0)
        self.bm_slice_lab = mark_dynamic(QLabel("0"))
        srow = QHBoxLayout()
        srow.addWidget(self.bm_slice, 1)
        srow.addWidget(self.bm_slice_lab)
        self.bm_render = self._reg("bm.render", QComboBox())
        fill_combo(self.bm_render, ["Solid Faces (Outer Shell)", "Wireframe Boxes (Outer Shell)", "Centroids (Points)"])
        self.bm_show2d = self._reg("bm.show2d", QCheckBox("Show in 2D View"))
        self.bm_show2d.setChecked(True)
        f.addRow("Color By", self.bm_color)
        f.addRow(self.bm_active_only)
        f.addRow(self.bm_use_cut)
        f.addRow("Cut-off Min", self.bm_cut_min)
        f.addRow("Cut-off Max", self.bm_cut_max)
        f.addRow("Slice Mode", self.bm_slice_mode)
        f.addRow("Slice Index", srow)
        f.addRow("Render Mode", self.bm_render)
        f.addRow(self.bm_show2d)
        f.addRow(self._btn("Update Display", self.on_bm_display))
        self.bm_slice_mode.currentIndexChanged.connect(lambda _=0: self._bm_slice_mode_changed())
        self.bm_slice.valueChanged.connect(self._bm_slice_moved)
        return w

    def _bm_page_summary(self):
        w = QWidget()
        f = QFormLayout(w)
        self.bm_sum_group = self._reg("bm.sumgroup", QComboBox())
        fill_combo(self.bm_sum_group, ["None", "Lithology", "Domain"])
        self.bm_sum_field = QComboBox()
        self.bm_cutoffs = self._reg("bm.cutoffs", QLineEdit("0, 0.5, 1"))
        self.bm_cutoffs.setMaxLength(200)
        self.bm_cutoffs.setToolTip("Comma-separated grade cut-offs (also used by Compare Grades); empty = no cut-off")
        self.bm_cmp_list = QListWidget()
        self.bm_cmp_list.setMaximumHeight(90)
        self.bm_cmp_list.setToolTip("Tick the grade attributes to compare (elements, or the same element estimated by "
                                    "IDW / nearest neighbour / kriging)")
        self.bm_export_active = self._reg("bm.exportactive", QCheckBox("Active blocks only"))
        self.bm_export_active.setChecked(True)
        f.addRow("Group By", self.bm_sum_group)
        f.addRow("Grade Attribute", self.bm_sum_field)
        f.addRow("Cut-offs", self.bm_cutoffs)
        f.addRow(self._btn("Resource Summary", self.on_bm_summary))
        f.addRow("Compare attributes", self.bm_cmp_list)
        f.addRow(self._btn("Compare Grades", self.on_bm_compare,
                           "Side-by-side tonnage, mean grade and metal of the ticked attributes for the Group By and "
                           "Cut-offs above"))
        f.addRow(self.bm_export_active)
        f.addRow(self._btn("View Block Table", self.on_bm_view_table))
        f.addRow(self._btn("Export CSV", self.on_bm_export))
        return w

    # ------------------------------------------------------------ grid definition
    def _bm_set(self, widget, value):
        widget.blockSignals(True)
        widget.setValue(value)
        widget.blockSignals(False)

    def _bm_size_changed(self, ax):
        if self._bm_ext is not None and not self._bm_lock:
            start, length = self._bm_ext[ax], self._bm_ext[3 + ax]
            d = self.bm_d[ax].value()
            self._bm_set(self.bm_n[ax], max(1, min(100000, int(math.ceil(length / d - 1e-9)))))
            self._bm_set(self.bm_o[ax], start + d / 2)
        self._bm_update_info()

    def _bm_count_changed(self, ax):
        if self._bm_ext is not None and not self._bm_lock:
            start, length = self._bm_ext[ax], self._bm_ext[3 + ax]
            d = length / self.bm_n[ax].value()
            self._bm_set(self.bm_d[ax], max(0.001, round(d, 3)))
            self._bm_set(self.bm_o[ax], start + self.bm_d[ax].value() / 2)
        self._bm_update_info()

    def _bm_update_info(self):
        n = 1
        for sp in self.bm_n:
            n *= sp.value()
        vol = self.bm_d[0].value() * self.bm_d[1].value() * self.bm_d[2].value()
        text = tr_msg("Total: %s blocks | Block volume: %s m3 | ~%d MB" % (format(n, ","), fmt_num(vol), n * 100 // 1000000))
        if n > bm.MAX_BLOCKS:
            text += tr_msg(" | exceeds the %s block limit" % format(bm.MAX_BLOCKS, ","))
        self.bm_info.setText(text)

    def _bm_grid_from_ui(self):
        g = bm.BlockGridSpec(self.bm_o[0].value(), self.bm_o[1].value(), self.bm_o[2].value(),
                             self.bm_d[0].value(), self.bm_d[1].value(), self.bm_d[2].value(),
                             self.bm_n[0].value(), self.bm_n[1].value(), self.bm_n[2].value())
        try:
            g.validate()
        except ValueError as exc:
            raise UserError(str(exc)) from exc
        return g

    @guard
    def on_bm_fit(self):
        src = ctext(self.bm_src)
        if src == "Drillholes":
            if self.drill is None or not self.drill.trajectories:
                raise UserError("Load the drillhole data first (Drillholes > Get Data).")
            b = self.drill.bounds()
        elif src == "Topography":
            if self.topo is None:
                raise UserError("Generate the topography first.")
            b = self.topo.bounds()
        elif src == "Geological Model":
            bs = [o.bounds for o in self.viewer.objects if o.group == "model" and o.bounds]
            if not bs:
                raise UserError("Build the geological model first (Geological Models > Build Model).")
            b = (min(x[0] for x in bs), max(x[1] for x in bs), min(x[2] for x in bs), max(x[3] for x in bs),
                 min(x[4] for x in bs), max(x[5] for x in bs))
        else:
            raise UserError("Custom: enter the origin, block size and block counts manually.")
        d = [sp.value() for sp in self.bm_d]
        try:
            grid = bm.fit_grid_to_bounds(b, d[0], d[1], d[2])
        except ValueError as exc:
            raise UserError(str(exc)) from exc
        self._bm_lock = True
        for ax, (o, n) in enumerate(((grid.origin_x, grid.nx), (grid.origin_y, grid.ny), (grid.origin_z, grid.nz))):
            self._bm_set(self.bm_o[ax], o)
            self._bm_set(self.bm_n[ax], n)
        self._bm_lock = False
        lo = (b[0] - 0.5 * d[0], b[2] - 0.5 * d[1], b[4] - 0.5 * d[2])
        ln = (b[1] - b[0] + d[0], b[3] - b[2] + d[1], b[5] - b[4] + d[2])
        self._bm_ext = lo + ln
        self._bm_update_info()
        self.msg("Extent fitted: %d x %d x %d = %s blocks." % (grid.nx, grid.ny, grid.nz,
                                                              format(grid.total_blocks, ",")), "Success")

    @guard
    def on_bm_create(self):
        grid = self._bm_grid_from_ui()
        density = self.bm_density.value()
        clip = self.bm_clip.isChecked() and self.topo is not None
        height_fn = self.topo.height_at if clip else None

        def work(progress, cancelled):
            model = bm.BlockModel.create("Block Model", grid, density)
            if height_fn is not None:
                bm.apply_topography_mask(model, height_fn)
            return model

        if self.bm_clip.isChecked() and self.topo is None:
            self.msg("No topography available - the grid is not clipped.", "Warning")
        self._run("Creating block grid", work, self._bm_new_model)

    def _bm_new_model(self, model):
        self.block_model = model
        self._bm_refresh_attr_combos()
        self._bm_slice_mode_changed()
        self.msg("Block grid created: %s blocks, %s active." % (format(model.grid.total_blocks, ","),
                                                                format(model.active_count(), ",")), "Success")
        self._update_block_display()

    def _bm_require_model(self):
        if self.block_model is None:
            raise UserError("Create a block grid first (Block Models > Grid Definition > Create Empty Grid).")
        return self.block_model

    # ------------------------------------------------------------ geology
    def _bm_refresh_sources(self):
        """Fills the geology source combo with the closed-mesh objects that are currently in the 3D scene."""
        keep = ctext(self.bm_geo_src)
        meshes = [o.name for o in self.viewer.objects if o.tris and o.group in MESH_GROUPS]
        self.bm_geo_src.blockSignals(True)
        fill_combo(self.bm_geo_src, [GEO_NONE, GEO_RBF] + [Raw(n) for n in meshes])
        i = find_value(self.bm_geo_src, keep)
        self.bm_geo_src.setCurrentIndex(i if i >= 0 else 0)
        self.bm_geo_src.blockSignals(False)
        keep_clip = ctext(self.bm_clip_src)
        fill_combo(self.bm_clip_src, [Raw(n) for n in meshes])
        j = find_value(self.bm_clip_src, keep_clip)
        self.bm_clip_src.setCurrentIndex(j if j >= 0 else 0)

    @guard
    def on_bm_assign_geology(self):
        model = self._bm_require_model()
        src = ctext(self.bm_geo_src)
        sub = self.bm_sub.currentIndex() + 1
        if src == GEO_NONE:
            raise UserError("Choose a geological domain source (the RBF model or a mesh).")
        if src == GEO_RBF:
            d = self._require_drill()
            order = [self.chrono.item(i).text() for i in range(self.chrono.count())]
            if len(order) < 2:
                raise UserError("The chronology contains fewer than two lithologies.")
            res, smooth = ctext(self.res_combo), self.smooth_combo.currentData()
            controls = self._interp_controls(order)

            def work(progress, cancelled):
                b = d.bounds()
                diag = math.sqrt((b[1] - b[0]) ** 2 + (b[3] - b[2]) ** 2 + (b[5] - b[4]) ** 2)
                samples = d.sample_geology(max(0.5, diag / 150.0), allowed=set(order))
                clf = modelling.StratigraphicClassifier(samples, order, b, res, smooth, cancelled=cancelled,
                                                        controls=controls)
                pts, owners = bm.sub_points(model, sub)
                labels = clf.classify(pts, progress=progress, cancelled=cancelled)
                bm.assign_dominant(model, "lithology", labels, owners)
                return len(set(owners))

            self._run("Assigning lithology to blocks", work, lambda n: self._bm_after_geology(
                "Lithology assigned to %s blocks." % format(n, ",")))
            return
        obj = next((o for o in self.viewer.objects if o.name == src and o.tris), None)
        if obj is None:
            raise UserError("The mesh '%s' is no longer in the 3D scene." % src)
        verts, tris, name = obj.verts, obj.tris, obj.name
        auto = self.bm_autorepair.isChecked()

        def work_mesh(progress, cancelled):
            v, t, report, info = modelling.prepare_for_inside(verts, tris, auto)
            pts, owners = bm.sub_points(model, sub)
            inside = meshquery.points_in_mesh(pts, v, t, progress=progress, cancelled=cancelled)
            return bm.assign_inside(model, "domain", name, inside, owners), report, info

        def done_mesh(res):
            n, report, info = res
            self._mesh_check_messages(name, report, info)
            self._bm_after_geology("Domain '%s': %s blocks inside." % (name, format(n, ",")))

        self._run("Assigning domain to blocks", work_mesh, done_mesh)

    def _bm_after_geology(self, text):
        self._bm_refresh_attr_combos()
        self.msg(text, "Success")
        self._update_block_display()

    # ------------------------------------------------------------ clipping
    @guard
    def on_bm_clip(self):
        model = self._bm_require_model()
        src, mode = ctext(self.bm_clip_src), ctext(self.bm_clip_mode)
        obj = next((o for o in self.viewer.objects if o.name == src and o.tris), None)
        if obj is None:
            raise UserError("Choose a mesh or surface from the 3D scene (import a wireframe or build a body first).")
        sub = self.bm_sub.currentIndex() + 1
        verts, tris, name = obj.verts, obj.tris, obj.name
        surface = "surface" in mode
        keep_selected = mode in ("Keep inside mesh", "Keep below surface", "Keep above surface")
        below = mode == "Keep below surface"
        auto = self.bm_autorepair.isChecked()

        def work(progress, cancelled):
            report = info = None
            pts, owners = bm.sub_points(model, sub)
            if surface:
                heights = meshquery.surface_heights(pts, verts, tris, progress=progress, cancelled=cancelled)
                chosen = [h is not None and (p[2] <= h if below else p[2] >= h) for p, h in zip(pts, heights)]
            else:
                v, t, report, info = modelling.prepare_for_inside(verts, tris, auto)
                chosen = meshquery.points_in_mesh(pts, v, t, progress=progress, cancelled=cancelled)
            return bm.clip_blocks(model, chosen, owners, keep_selected), report, info

        def done(res):
            (removed, kept), report, info = res
            if report is not None:
                self._mesh_check_messages(name, report, info)
            self._bm_after_geology("Clipped by '%s': %s blocks removed, %s kept." % (name, format(removed, ","),
                                                                                       format(kept, ",")))

        self._run("Clipping blocks", work, done)

    # ------------------------------------------------------------ grade estimation
    def _bm_job_samples(self, d, rows, cut, mode, composite):
        """Samples [(x, y, z, value, lithology)] of one assay field (composited when composite is not None)."""
        tmp = DrillholeData()
        tmp.load_assays(rows)
        if not tmp.assays:
            return None, tmp.warnings
        intervals = tmp.assays
        if composite is not None:
            intervals, info = composite_intervals(intervals, **composite)
            tmp.warnings.append("Compositing: %d intervals -> %d composites of %g m" % (
                info["in"], info["out"], composite["length"]))
        lookup = d.lithology_lookup()
        samples = []
        for hid, f_, t_, v in intervals:
            traj = d.trajectories.get(hid)
            if traj is None:
                continue
            if mode == "exclude" and v > cut:
                continue
            mid = (f_ + t_) / 2.0
            x, y, z = traj.position_at(mid)
            lith = DrillholeData.lookup_at(lookup[hid], mid) if hid in lookup else None
            samples.append((x, y, z, min(v, cut) if mode == "cap" else v, lith or ""))
        return samples, tmp.warnings

    def _bm_ellipsoid(self):
        if not self.bm_aniso.isChecked():
            return None
        try:
            return Ellipsoid(self.bm_az.value(), self.bm_dip.value(), self.bm_pitch.value(), self.bm_rint.value(),
                             self.bm_rmin.value())
        except ValueError as exc:
            raise UserError(str(exc)) from exc

    def _bm_variogram(self):
        try:
            return Variogram(ctext(self.bm_vg_kind), self.bm_vg_nug.value(), self.bm_vg_sill.value(),
                             self.bm_vg_range.value())
        except ValueError as exc:
            raise UserError(str(exc)) from exc

    @guard
    def on_bm_estimate(self):
        model = self._bm_require_model()
        d = self._require_drill()
        assay = self._need(self.assay_layer.layer(), "Assay")
        first = self._field(self.bm_assay, "Assay Field")
        fields = [first] + [self.bm_more.item(i).text() for i in range(self.bm_more.count())
                            if self.bm_more.item(i).checkState() == Qt.CheckState.Checked]
        cut, mode = self.bm_cut.value(), ctext(self.bm_cut_mode)
        method = ctext(self.bm_method)
        if self.bm_max.value() < self.bm_min.value():
            raise UserError("Max Samples must not be smaller than Min Samples.")
        composite = self._composite_params() if self.bm_use_comp.isChecked() else None
        ellipsoid = self._bm_ellipsoid()
        variogram = self._bm_variogram() if method == "Ordinary Kriging" else None
        restrict = self.bm_restrict.isChecked()
        if restrict and not any(model.attributes.get("lithology", ())):
            raise UserError("Restrict estimation by domain needs a lithology: run Assign Geology first.")
        jobs = []
        for field in fields:
            rows = self._read_tipped(assay, [self._field(self.a_id, "Assay HoleID"),
                                             self._field(self.a_from, "Assay From"),
                                             self._field(self.a_to, "Assay To"), field], (False, True, True, True))
            samples, warns = self._bm_job_samples(d, rows, cut, mode, composite)
            for w in warns[:3]:
                QgsMessageLog.logMessage(tr_msg(w), LOG_TAG, lvl("Warning"))
            if samples is None:
                raise UserError("Estimate Grade: field %s has no valid numeric intervals." % field)
            if not samples:
                raise UserError("No assay samples are left after the top cut / missing trajectories.")
            attr = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in field) or "grade"
            attr += METHOD_SUFFIX[method]
            if attr in RESERVED or attr.endswith("_n"):
                attr = "est_" + attr
            jobs.append((attr, samples))
        params = (self.bm_power.value(), self.bm_radius.value(), self.bm_min.value(), self.bm_max.value())

        def work(progress, cancelled):
            done = []
            for k, (attr, samples) in enumerate(jobs):
                def sub_progress(p, k=k):
                    progress((k + p) / len(jobs))
                if method == "IDW":
                    n = estimation.estimate_idw(model, samples, attr, params[0], params[1], params[2], params[3],
                                                restrict, "lithology", sub_progress, cancelled, ellipsoid)
                elif method == "Nearest Neighbour":
                    n = estimation.estimate_nn(model, samples, attr, params[1], restrict, "lithology", sub_progress,
                                               cancelled, ellipsoid)
                else:
                    n = estimation.estimate_ok(model, samples, attr, variogram, params[1], params[2], params[3],
                                               restrict, "lithology", sub_progress, cancelled, ellipsoid)
                done.append((attr, n))
            return done

        self._run("Estimating grade (%s)" % tr(method), work, self._bm_after_estimate)

    def _bm_after_estimate(self, done):
        model = self.block_model
        self._bm_refresh_attr_combos()
        i = find_value(self.bm_color, done[0][0])
        if i >= 0:
            self.bm_color.setCurrentIndex(i)
        for note in accel.pop_notes():
            QgsMessageLog.logMessage(note, LOG_TAG, lvl("Warning"))
        for attr, n in done:
            self.msg("Estimated %s of %s active blocks (field %s)." % (format(n, ","), format(model.active_count(), ","),
                                                                       attr), "Success")
        self._update_block_display()

    # ------------------------------------------------------------ attributes
    def _bm_refresh_attr_combos(self):
        m = self.block_model
        self._data_schedule()
        if m is None:
            return
        numeric = m.numeric_attributes()
        shown = [k for k in numeric if not k.endswith("_n")]       # grade attributes, _kv and domain fractions too
        keep = ctext(self.bm_color)
        self.bm_color.blockSignals(True)
        fill_combo(self.bm_color, ["Active", "Lithology", "Domain"] + [Raw(k) for k in shown])
        i = find_value(self.bm_color, keep)
        self.bm_color.setCurrentIndex(i if i >= 0 else 0)
        self.bm_color.blockSignals(False)
        self._bm_fill_compare(shown)
        for combo in (self.bm_sum_field, self.bs_battr, self.h_battr, self.dist_battr):
            cur = ctext(combo)
            fill_combo(combo, (["(none)"] if combo is self.bm_sum_field else []) + [Raw(k) for k in shown])
            j = find_value(combo, cur)
            combo.setCurrentIndex(j if j >= 0 else 0)

    def _bm_column_values(self, attr):
        """Numeric values of active blocks of one attribute (for the charts)."""
        m = self._bm_require_model()
        col = m.attributes.get(attr)
        if col is None:
            raise UserError("Choose a block attribute (create and estimate the block model first).")
        act = m.attributes["active"]
        return [v for v, a in zip(col, act) if a and isinstance(v, (int, float)) and not isinstance(v, bool)
                and v == v]

    # ------------------------------------------------------------ display
    def _bm_slice_mode_changed(self):
        m = self.block_model
        mode = self.bm_slice_mode.currentIndex()
        top = 0
        if m is not None and mode > 0:
            top = (m.grid.nx, m.grid.ny, m.grid.nz)[mode - 1] - 1
        self.bm_slice.blockSignals(True)
        self.bm_slice.setRange(0, max(0, top))
        self.bm_slice.setValue(0)
        self.bm_slice.blockSignals(False)
        self.bm_slice_lab.setText("0")
        self._bm_timer.start()

    def _bm_slice_moved(self, value):
        self.bm_slice_lab.setText(str(value))
        self._bm_timer.start()          # debounced redraw

    def _safe_update_display(self):
        if getattr(self, "_alive", True):
            self.on_bm_display()

    @guard
    def on_bm_display(self):
        self._update_block_display()

    def _bm_colors(self, m, key, vis):
        """(colors per block, legend dict) for the chosen Color By attribute."""
        n = m.grid.total_blocks
        colors = [None] * n
        act = m.attributes["active"]
        if key == "Active":
            for i in range(n):
                if vis[i]:
                    colors[i] = (80, 170, 90) if act[i] else (200, 90, 90)
            return colors, {"title": tr("Active"),
                            "items": [(tr("Active"), (80, 170, 90)), (tr("air / inactive"), (200, 90, 90))]}
        if key in ("Lithology", "Domain"):
            col = m.attributes[key.lower()]
            cats = sorted({col[i] for i in range(n) if vis[i] and col[i]})
            if key == "Lithology":
                cmap = {c: self.lith_colors.get(c) or PALETTE[k % len(PALETTE)] for k, c in enumerate(cats)}
            else:
                cmap = category_colors(cats)
            for i in range(n):
                if vis[i]:
                    colors[i] = cmap.get(col[i], GRAY)
            items = [(c, cmap[c]) for c in cats] + [(tr("(none)"), GRAY)]
            return colors, {"title": tr(key), "items": items}
        col = m.attributes[key]
        vals = sorted(v for i, v in enumerate(col) if vis[i] and isinstance(v, (int, float)) and v == v)
        if not vals:
            for i in range(n):
                if vis[i]:
                    colors[i] = GRAY
            return colors, {"title": key, "items": [(tr("no values"), GRAY)]}
        lo, hi = percentile(vals, 2), percentile(vals, 98)
        if hi <= lo:
            lo, hi = vals[0], vals[-1]
        if hi <= lo:
            hi = lo + 1.0
        for i in range(n):
            if vis[i]:
                v = col[i]
                colors[i] = ramp_color((v - lo) / (hi - lo)) if isinstance(v, (int, float)) and v == v else GRAY
        return colors, {"title": "%s (2-98 %%)" % key, "range": (lo, hi)}

    def _update_block_display(self):
        m = self.block_model
        self.viewer.remove_group("blockmodel")
        if m is None:
            self._refresh_lists()
            return
        key = ctext(self.bm_color) or "Active"
        if key not in ("Active", "Lithology", "Domain") and key not in m.attributes:
            key = "Active"              # stale choice left over from a previous model
        numeric_key = key not in ("Active", "Lithology", "Domain")
        mode = self.bm_slice_mode.currentIndex()
        axis = AXES[mode - 1] if mode > 0 else None
        vmin = self.bm_cut_min.value() if (self.bm_use_cut.isChecked() and numeric_key) else None
        vmax = self.bm_cut_max.value() if (self.bm_use_cut.isChecked() and numeric_key) else None
        if key in ("Lithology", "Domain") and not any(m.attributes[key.lower()]):
            self.msg("%s is empty - run Assign Geology first. Colouring by Active instead." % tr(key), "Warning")
            key, numeric_key = "Active", False
        vis = bm.compute_visible(m, self.bm_active_only.isChecked(), key if numeric_key else None, vmin, vmax,
                                 axis, self.bm_slice.value())
        count = sum(vis)
        colors, legend = self._bm_colors(m, key, vis)
        self._bm_cache = (vis, colors)
        render = ctext(self.bm_render)
        points = render.startswith("Centroids")
        auto = (not points) and (count > MAX_SOLID_BLOCKS or (count > AUTO_POINTS_LIMIT and axis is None))
        first = not self.viewer.objects
        if count > MAX_DISPLAY_BLOCKS:
            self.viewer.legend = None
            self._refresh_lists()
            self._refresh_2d()
            self.msg("%s blocks match the filter - too many to draw (limit %s). Use a slice or a cut-off."
                     % (format(count, ","), format(MAX_DISPLAY_BLOCKS, ",")), "Warning")
            return
        if count == 0:
            self.viewer.legend = None
            self._refresh_lists()
            self._refresh_2d()
            self.msg("No blocks match the current filter.", "Warning")
            return
        if points or auto:
            obj = SceneObject("Block Model", "blockmodel", segs=bm.centroid_segments(m, vis, colors), seg_width=4.0)
            note = tr_msg("Showing centroids (%s blocks)." % format(count, ","))
            if auto:
                note += tr_msg(" Enable Slice Mode or a cut-off for solid blocks.")
        else:
            wire = render.startswith("Wireframe")
            mesh = bm.build_display_mesh(m, vis, colors, wireframe=wire)
            if wire:
                obj = SceneObject("Block Model", "blockmodel", segs=mesh["segs"], seg_width=1.2)
            else:
                obj = SceneObject("Block Model", "blockmodel", mesh["verts"], mesh["tris"], color=GRAY,
                                  tri_colors=mesh["tri_colors"])
            note = tr_msg("Showing %s blocks (%s outer faces)." % (format(count, ","), format(mesh["faces"], ",")))
        self._add_object(obj, fit=first)
        self.viewer.legend = legend
        self.viewer._invalidate()
        self._refresh_2d()
        self.status.setText(note)

    def _bm_rects_for(self, sec):
        """Block rectangles for the 2D view of one section (empty when the option is off)."""
        if self.block_model is None or self._bm_cache is None or not self.bm_show2d.isChecked():
            return []
        vis, colors = self._bm_cache
        return bm.section_block_rects(sec, self.block_model, vis, colors, self.buffer_spin.value())

    # ------------------------------------------------------------ summary / table / export
    @guard
    def on_bm_summary(self):
        m = self._bm_require_model()
        bm.update_tonnage(m, self.bm_density.value())
        field = ctext(self.bm_sum_field)
        field = None if field in ("", "(none)") else field
        group = {"None": None, "Lithology": "lithology", "Domain": "domain"}[ctext(self.bm_sum_group)]
        if group and not any(m.attributes[group]):
            raise UserError("The %s attribute is empty - run Assign Geology first." % group)
        try:
            cutoffs = bm.parse_cutoffs(self.bm_cutoffs.text())
        except ValueError as exc:
            raise UserError(str(exc)) from exc
        if cutoffs and field is None:
            raise UserError("Cut-offs need a grade attribute.")
        rows = bm.compute_resource_summary(m, field, group, cutoffs)
        suffix = tr_msg(", by %s" % group) if group else ""
        self._bm_show_table([tr(h) for h in bm.SUMMARY_COLUMNS], rows,
                            tr_msg("Resource Summary - %s%s" % (tr(field or "no grade"), suffix)))

    def _bm_show_table(self, headers, rows, title):
        self.table.clear()
        self.table.setColumnCount(len(headers))
        self.table.setHorizontalHeaderLabels(list(headers))
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, v in enumerate(row):
                if v is None:
                    txt = ""
                elif isinstance(v, float):
                    txt = "%.6g" % v
                else:
                    txt = str(v)
                self.table.setItem(r, c, QTableWidgetItem(txt))
        self.table.setUpdatesEnabled(True)
        self.table_title.setText(title)
        self.tabs.setCurrentIndex(3)

    @guard
    def on_bm_view_table(self):
        m = self._bm_require_model()
        g = m.grid
        attrs = list(m.attributes)
        headers = ["IX", "IY", "IZ", "X", "Y", "Z"] + attrs
        limit = max(200, min(5000, 100000 // len(headers)))
        act = m.attributes["active"]
        only_active = self.bm_export_active.isChecked()
        rows = []
        for idx in range(g.total_blocks):
            if only_active and not act[idx]:
                continue
            ix, iy, iz = g.ijk(idx)
            rows.append([ix, iy, iz] + list(g.center(ix, iy, iz)) + [m.attributes[a][idx] for a in attrs])
            if len(rows) >= limit:
                break
        self._bm_show_table(headers, rows, tr_msg("Block table (first %d blocks%s)" % (
            len(rows), tr(", active only") if only_active else "")))

    @guard
    def on_bm_export(self):
        m = self._bm_require_model()
        path, _ = QFileDialog.getSaveFileName(self, "Export block model", "block_model.csv", "CSV (*.csv)")
        if not path:
            return
        with file_errors():
            n = bm.export_csv(m, path, self.bm_export_active.isChecked())
        self.msg("Exported %s blocks: %s" % (format(n, ","), path), "Success")
