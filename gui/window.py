"""Stand-alone window of the Implicit Modeller plugin (similar to the native QGIS 3D map window)."""
import contextlib
import html
import json
import math
import os
import time
from functools import partial

from qgis.core import (QgsApplication, QgsFeedback, QgsMessageLog, QgsPointCloudLayer, QgsProject,
                       QgsRasterLayer)
from qgis.gui import QgsColorDialog
from qgis.PyQt.QtCore import QSize, Qt, QTimer, pyqtSignal
from qgis.PyQt.QtGui import QColor, QIcon, QPixmap
from qgis.PyQt.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox,
                                 QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                                 QListWidgetItem, QMainWindow, QMenu, QMessageBox, QProgressBar, QPushButton,
                                 QSpinBox, QToolButton,
                                 QSplitter, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout,
                                 QWidget)

from ..core import accel
from ..core.i18n import tr, tr_msg
from ..core import meshio
from ..core import assays as assaylib
from ..core import crsrows
from ..core.progress import EtaEstimator, format_duration
from ..core import contacts
from ..core import faults as faultlib
from ..core import interpretation, modelling, stats, viewstate
from ..core.export import write_obj
from ..core.section import build_section
from ..core.topography import Topography
from ..core.util import PALETTE, category_colors, percentile, ramp_color, to_float
from . import qgis_compat
from .accordion import Accordion
from .chronology_panel import ChronologyMixin
from .block_panel import BlockModelMixin
from .combo_i18n import ctext, fill_combo, select_value
from .assay_panel import AssayPanelMixin
from .data_panel import DataPanelMixin
from .geostat_panel import GeostatMixin
from .faults_panel import FaultsMixin
from .flow_layout import FlowLayout
from .progress_dialog import ProgressDialog
from .interpret_panel import InterpretationMixin
from .mesh_panel import MeshQualityMixin
from .section_panel import SectionToolsMixin
from .view_panel import ViewPanelMixin
from .common import LOG_TAG, UserError, call_guarded, file_errors, guard, lvl, make_spin
from .file_loader import HELP, format_help, open_file_as_layer, table_filter, topo_filter
from .icons import icon
from .retranslate import mark_dynamic, retranslate_widgets, set_text
from .settings_panel import SettingsMixin, plugin_version
from .side_panel import SidePanel
from .structural_panel import StructuralMixin
from .validation_panel import ValidationMixin
from .tasks import FuncTask
from .viewer3d import FOV, SceneObject, Viewer3D
from .widgets import GEOM_X, GEOM_Y, GEOM_Z, ColorButton, FieldCombo, LayerCombo
from .widgets2d import ChartCanvas, SectionView

LIGHT_BG = QColor(225, 240, 248)
DARK_BG = QColor(32, 34, 40)


def _label_ge(threshold, value):
    """Indicator label: +1 for a value >= the threshold, otherwise -1."""
    return 1.0 if value >= threshold else -1.0


MAX_CONFIG_BYTES = 5 * 1024 * 1024      # settings files are a few kB; larger files are not settings


class ImplicitModellerWindow(DataPanelMixin, AssayPanelMixin, GeostatMixin, MeshQualityMixin, SectionToolsMixin,
                             InterpretationMixin, StructuralMixin, FaultsMixin, ChronologyMixin,
                             ValidationMixin, ViewPanelMixin, SettingsMixin,
                             BlockModelMixin, QMainWindow):
    """Stand-alone non-modal window above the main QGIS window."""

    visibilityChanged = pyqtSignal(bool)

    def __init__(self, iface, parent=None):
        super().__init__(parent, Qt.WindowType.Window)
        self.setWindowTitle("Implicit Modeller")
        self.setObjectName("ImplicitModellerWindow")
        self.iface = iface
        self.topo = None
        self.drill = None
        self.plot_segs = []
        self.sections = []          # [(SectionData, SceneObject)]
        self.lith_colors = {}
        self.error_dialogs, self._box_open = True, False
        self.task_dialog = ProgressDialog(self, self._cancel_task)
        self._task = None
        self._on_cancel = None               # extra cancel action of the running task (e.g. QgsFeedback.cancel)
        self._crs_announced = set()          # reprojection messages already shown (layer id, CRS pair)
        self._alive = True
        self._last_dir = ""
        self._loading_settings = True       # nothing is written to the profile while the UI is being set up
        self.msg_duration = 8
        self.show_success = True
        self._init_block_state()
        self._persist = {}
        self._build_ui()
        self._load_settings()               # language, theme, window geometry, folders, NumPy, ...
        self._interp_load()                 # saved interpretation points of the project (once, not on every translation)
        QgsProject.instance().readProject.connect(self._on_project_read_interp)
        QgsProject.instance().readProject.connect(self._on_project_read_faults)
        QgsProject.instance().readProject.connect(self._contacts_load)
        QgsProject.instance().cleared.connect(self._contacts_load)
        QgsProject.instance().cleared.connect(self._on_project_read_faults)      # a new project has no faults

    # ================================================================ UI
    def _build_ui(self):
        root = QWidget()
        outer = QVBoxLayout(root)
        outer.setContentsMargins(4, 4, 4, 4)
        split = QSplitter(Qt.Orientation.Horizontal)
        self.left = self._build_left()
        outer.addWidget(self._build_top())
        split.addWidget(self.left)
        split.addWidget(self._build_right())
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setChildrenCollapsible(False)
        self.left.attach(split)
        outer.addWidget(split, 1)
        row = QHBoxLayout()
        self.status = mark_dynamic(QLabel(tr("Ready.")))
        self.status.setTextFormat(Qt.TextFormat.PlainText)       # object / layer names may contain < >
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setMaximumWidth(220)
        self.progress.hide()
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.hide()
        self.btn_cancel.clicked.connect(self._cancel_task)
        row.addWidget(self.status, 1)
        row.addWidget(self.progress)
        row.addWidget(self.btn_cancel)
        outer.addLayout(row)
        self.viewer.statusMessage.connect(self.status.setText)
        self.setCentralWidget(root)
        self._data_connect()                 # reads the viewer and the combos, so everything must exist by now
        self._faults_load()                  # the faults of the open project
        self._contacts_load()
        self.setMinimumSize(900, 560)
        self.resize(1320, 840)
        self.left.refresh_width()

    def showEvent(self, event):
        super().showEvent(event)
        self.left.refresh_width()           # the real window size is known only now
        self.visibilityChanged.emit(True)

    def closeEvent(self, event):
        self._save_geometry()
        super().closeEvent(event)            # the window is only hidden; computations and data are kept
        self.visibilityChanged.emit(False)

    def retranslate_ui(self):
        """Re-applies the active language to everything that is already on screen."""
        retranslate_widgets(self)
        self.left.refresh_width()
        self._update_topo_widgets()
        self._bm_update_info()
        self._data_refresh()
        self._libs_refresh()
        self._interp_refresh_units()
        self._faults_refresh()
        self._contacts_refresh()
        self.set_version.setText(tr_msg("Implicit Modeller %s (QGIS 4)" % plugin_version()))
        self._refresh_lists()
        for button in self.findChildren(ColorButton):
            button.setColorDialogTitle(tr("Select Color"))
        for w in (self.viewer, self.view2d, self.chart):
            w.update()

    def _reg(self, key, widget):
        self._persist[key] = widget
        return widget

    def _layer_row(self, combo, kind="table"):
        """A layer combo with a '...' button that opens a data file (CSV, Excel, ODS, GeoJSON, DEM, LAS, ...)."""
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(combo, 1)
        btn = QToolButton()
        btn.setText("...")
        btn.setToolTip(HELP["topo" if kind == "topo" else "table"])       # translated by retranslate_widgets
        btn.clicked.connect(lambda checked=False, c=combo, k=kind: self.on_load_file(c, k))
        h.addWidget(btn)
        return row

    @guard
    def on_load_file(self, combo, kind):
        path, _ = QFileDialog.getOpenFileName(self, tr("Open data file"), self._start_dir(),
                                              topo_filter() if kind == "topo" else table_filter())
        if not path:
            return
        self._remember_dir(path)
        layer = open_file_as_layer(path, kind, self)
        if layer is None:
            return
        if not combo.select_layer(layer):
            raise UserError("The file was loaded into the project, but it cannot be used here (wrong layer type).")
        self.msg("Opened %s." % os.path.basename(path), "Success")

    def _icon_btn(self, name, fn, tip):
        b = QPushButton()
        b.setIcon(icon(name))
        b.setIconSize(QSize(24, 24))
        b.setFixedSize(38, 34)
        b.setToolTip(tip)
        b.clicked.connect(lambda checked=False, f=fn: f())
        return b

    def _btn(self, text, fn, tip=None):
        b = QPushButton(text)
        b.clicked.connect(lambda checked=False, f=fn: f())
        if tip:
            b.setToolTip(tip)
        return b

    # ---------------------------------------------------------------- left
    def _build_left(self):
        tb = SidePanel()
        data_page = self._page_data()
        tb.addItem(data_page, "Data")
        tb.addItem(self._page_topography(), "Topography")
        tb.addItem(self._page_drillholes(), "Drillholes")
        tb.addItem(self._page_wireframing(), "Wireframing")
        tb.addItem(self._page_models(), "Geological Models")
        tb.addItem(self._page_blocks(), "Block Models")
        tb.addItem(self._page_charts(), "Charts")
        tb.addItem(self._page_validation(), "Validation")
        tb.addItem(self._build_settings_tab(), "Settings")
        return tb

    def _page_topography(self):
        w = QWidget()
        f = QFormLayout(w)
        self.topo_layer = self._reg("topo.layer", LayerCombo(prefer=("topo", "dem"),
                                                             kinds=("vector", "raster", "pointcloud")))
        self.topo_hint = mark_dynamic(QLabel(""))
        self.topo_hint.setWordWrap(True)
        self.topo_x = self._reg("topo.x", FieldCombo(self.topo_layer, "x", geometry=True))
        self.topo_y = self._reg("topo.y", FieldCombo(self.topo_layer, "y", geometry=True))
        self.topo_z = self._reg("topo.z", FieldCombo(self.topo_layer, "z", geometry=True))
        self.topo_cells = self._reg("topo.cells", QSpinBox())
        self.topo_cells.setRange(10, 300)
        self.topo_cells.setValue(80)
        self.topo_cells.setToolTip("Number of topography grid cells along the longer side")
        self.topo_maxpts = self._reg("topo.maxpts", QSpinBox())
        self.topo_maxpts.setRange(1000, 2000000)
        self.topo_maxpts.setSingleStep(10000)
        self.topo_maxpts.setValue(150000)
        self.topo_color = self._reg("topo.color", ColorButton((0, 0, 255)))
        f.addRow("Topography", self._layer_row(self.topo_layer, "topo"))
        f.addRow(self.topo_hint)
        f.addRow("X", self.topo_x)
        f.addRow("Y", self.topo_y)
        f.addRow("Z", self.topo_z)
        f.addRow("Grid cells", self.topo_cells)
        f.addRow("Max points", self.topo_maxpts)
        f.addRow("Topo Color", self.topo_color)
        f.addRow(self._btn("Generate Topography", self.on_generate_topo))
        self.btn_section = self._btn("Create Section", self.on_create_section,
                                     "Digitise the section trace directly in the 3D view")
        f.addRow(self.btn_section)
        self.topo_layer.currentIndexChanged.connect(lambda _=0: self._update_topo_widgets())
        self._update_topo_widgets()
        return w

    def _update_topo_widgets(self):
        """Enables only the controls that are used for the selected layer kind."""
        lyr = self.topo_layer.layer()
        is_raster = isinstance(lyr, QgsRasterLayer)
        is_pc = isinstance(lyr, QgsPointCloudLayer)
        is_vec = lyr is not None and not is_raster and not is_pc
        for combo in (self.topo_x, self.topo_y, self.topo_z):
            combo.setEnabled(is_vec)
        self.topo_maxpts.setEnabled(is_pc)
        self.topo_cells.setEnabled(lyr is not None)
        if lyr is None:
            text = "Load a DEM (raster), a point cloud (LAS/LAZ) or a table of X, Y, Z points."
        elif is_raster:
            text = "DEM: elevation from band 1, resampled to a grid of Grid cells."
        elif is_pc:
            text = "Point cloud: at most Max points points are loaded (the layer index must be finished)."
        else:
            text = "Point table: choose the X, Y, Z fields (or coordinates from the geometry)."
        self.topo_hint.setText(tr(text) + "\n" + format_help("topo"))

    def _page_drillholes(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(2, 2, 2, 2)
        inner = Accordion(exclusive=True, sub=True)
        # tables
        w = QWidget()
        f = QFormLayout(w)
        self.collar_layer = self._reg("collar.layer", LayerCombo(prefer="collar"))
        self.survey_layer = self._reg("survey.layer", LayerCombo(prefer="survey"))
        self.geo_layer = self._reg("geology.layer", LayerCombo(allow_none=True, prefer="geol"))
        self.assay_layer = self._reg("assay.layer", LayerCombo(allow_none=True, prefer="assay"))
        f.addRow("Collar", self._layer_row(self.collar_layer))
        f.addRow("Survey", self._layer_row(self.survey_layer))
        f.addRow("Geology", self._layer_row(self.geo_layer))
        f.addRow("Assay", self._layer_row(self.assay_layer))
        self.chk_dip = self._reg("dip.negdown", QCheckBox("Dip: negative = down (-90° vertically down)"))
        self.chk_dip.setChecked(True)
        f.addRow(self.chk_dip)
        hint = QLabel("Load the Collar / Survey / Geology / Assay tables into QGIS as layers without geometry "
                      "(Add Delimited Text Layer > No geometry, Detect field types). Sample data: sample_data/.")
        hint.setWordWrap(True)
        f.addRow(hint)
        formats = QLabel(HELP["table"])
        formats.setWordWrap(True)
        f.addRow(formats)
        inner.addItem(w, "Drillhole Tables")
        # collar
        w = QWidget()
        f = QFormLayout(w)
        self.c_id = self._reg("collar.id", FieldCombo(self.collar_layer, "holeid"))
        self.c_x = self._reg("collar.x", FieldCombo(self.collar_layer, "x"))
        self.c_y = self._reg("collar.y", FieldCombo(self.collar_layer, "y"))
        self.c_z = self._reg("collar.z", FieldCombo(self.collar_layer, "z"))
        for t, c in (("HoleID", self.c_id), ("X", self.c_x), ("Y", self.c_y), ("Z", self.c_z)):
            f.addRow(t, c)
        f.addRow(self._btn("View Table", lambda: self.on_view_table(self.collar_layer)))
        inner.addItem(w, "Collar Fields")
        # survey
        w = QWidget()
        f = QFormLayout(w)
        self.s_id = self._reg("survey.id", FieldCombo(self.survey_layer, "holeid"))
        self.s_dip = self._reg("survey.dip", FieldCombo(self.survey_layer, "dip"))
        self.s_az = self._reg("survey.az", FieldCombo(self.survey_layer, "azimuth"))
        self.s_depth = self._reg("survey.depth", FieldCombo(self.survey_layer, "depth"))
        for t, c in (("HoleID", self.s_id), ("Dip", self.s_dip), ("Azimuth", self.s_az), ("Depth", self.s_depth)):
            f.addRow(t, c)
        f.addRow(self._btn("View Table", lambda: self.on_view_table(self.survey_layer)))
        inner.addItem(w, "Survey Fields")
        # geology
        w = QWidget()
        f = QFormLayout(w)
        self.g_id = self._reg("geology.id", FieldCombo(self.geo_layer, "holeid"))
        self.g_from = self._reg("geology.from", FieldCombo(self.geo_layer, "from"))
        self.g_to = self._reg("geology.to", FieldCombo(self.geo_layer, "to"))
        self.g_lith = self._reg("geology.lith", FieldCombo(self.geo_layer, "lithology"))
        for t, c in (("HoleID", self.g_id), ("From", self.g_from), ("To", self.g_to), ("Lithology", self.g_lith)):
            f.addRow(t, c)
        f.addRow(self._btn("View Table", lambda: self.on_view_table(self.geo_layer)))
        inner.addItem(w, "Geology Fields")
        # assay
        w = QWidget()
        f = QFormLayout(w)
        self.a_id = self._reg("assay.id", FieldCombo(self.assay_layer, "holeid"))
        self.a_from = self._reg("assay.from", FieldCombo(self.assay_layer, "from"))
        self.a_to = self._reg("assay.to", FieldCombo(self.assay_layer, "to"))
        self.a_val = self._reg("assay.value", FieldCombo(self.assay_layer, "assay"))
        for t, c in (("HoleID", self.a_id), ("From", self.a_from), ("To", self.a_to), ("Assay", self.a_val)):
            f.addRow(t, c)
        f.addRow(self._btn("View Table", lambda: self.on_view_table(self.assay_layer)))
        self._assay_form_rows(f)
        inner.addItem(w, "Assay Fields")
        inner.addItem(self._page_compositing(), "Compositing")
        inner.addItem(self._page_section_from_holes(), "Section from Holes")
        lay.addWidget(inner, 1)
        # mode and actions
        box = QWidget()
        g = QFormLayout(box)
        row = QHBoxLayout()
        self.chk_num = self._reg("plot.numeric", QCheckBox("Numeric"))
        self.chk_cat = self._reg("plot.categoric", QCheckBox("Categoric"))
        self.chk_cat.setChecked(True)
        self.chk_num.toggled.connect(lambda on: on and self.chk_cat.setChecked(False))
        self.chk_cat.toggled.connect(lambda on: on and self.chk_num.setChecked(False))
        row.addWidget(self.chk_num)
        row.addWidget(self.chk_cat)
        g.addRow(row)
        self.chk_names = self._reg("plot.names", QCheckBox("Hole names"))
        g.addRow(self.chk_names)
        g.addRow("Desurvey", self._btn("Get Data", self.on_get_data))
        g.addRow("3D Plot", self._btn("Plot Drillholes", self.on_plot_drillholes))
        lay.addWidget(box)
        return page

    def _page_wireframing(self):
        inner = Accordion(exclusive=True, sub=True)
        # grade shells
        w = QWidget()
        f = QFormLayout(w)
        self.gs_grade = self._reg("gs.grade", FieldCombo(self.assay_layer, "assay", numeric_only=True))
        self.gs_min = self._reg("gs.min", make_spin(-1e9, 1e12, 0.5))
        self.gs_max = self._reg("gs.max", make_spin(-1e9, 1e12, 2.0))
        self.gs_int = self._reg("gs.interval", make_spin(1e-6, 1e12, 0.5))
        f.addRow("Grade", self.gs_grade)
        f.addRow("Min", self.gs_min)
        f.addRow("Max", self.gs_max)
        f.addRow("Interval", self.gs_int)
        f.addRow(self._btn("Generate Grade Shell", self.on_grade_shells,
                           "Experimental: indicator RBF isosurface for every threshold"))
        inner.addItem(w, "Grade Shells")
        # lithologies
        w = QWidget()
        f = QFormLayout(w)
        self.lw_lith = QComboBox()
        self.lw_type = QComboBox()
        fill_combo(self.lw_type, ["Deposit", "Vein"])
        f.addRow("Lithology", self.lw_lith)
        f.addRow("Type", self.lw_type)
        f.addRow(self._btn("Model Lithology", self.on_model_lithology,
                           "Stand-alone body of one lithology (run Get Data first)"))
        inner.addItem(w, "Lithologies")
        # external
        w = QWidget()
        f = QFormLayout(w)
        self.wf_name = QLineEdit()
        self.wf_path = QLineEdit()
        browse = QPushButton("…")
        browse.setMaximumWidth(30)
        browse.clicked.connect(lambda checked=False: self.on_browse_dxf())
        prow = QHBoxLayout()
        prow.addWidget(self.wf_path)
        prow.addWidget(browse)
        f.addRow("Wireframe Name", self.wf_name)
        f.addRow("Path", prow)
        f.addRow(self._btn("Import", self.on_import_wireframe))
        formats = QLabel(HELP["mesh"])
        formats.setWordWrap(True)
        f.addRow(formats)
        inner.addItem(w, "External Wireframe")
        inner.addItem(self._page_mesh_quality(), "Mesh Quality")
        return inner

    def _page_models(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(QLabel("Chronology - drag to reorder:\nyoungest at the top > oldest at the bottom"))
        self.chrono = QListWidget()
        self.chrono.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.chrono.setMinimumHeight(140)
        lay.addWidget(self.chrono, 1)
        lay.addWidget(self._page_contacts())
        lay.addWidget(self._btn("Build Model", self.on_build_model))
        box = QGroupBox("Model Type")
        f = QFormLayout(box)
        self.res_combo = self._reg("model.resolution", QComboBox())
        fill_combo(self.res_combo, list(modelling.RESOLUTIONS))
        self.res_combo.setCurrentIndex(1)
        self.smooth_combo = self._reg("model.smoothing", QComboBox())
        fill_combo(self.smooth_combo, [("Low (follows data closely)", 1e-4), ("Normal", 1e-3), ("High (smoother)", 1e-2)])
        self.smooth_combo.setCurrentIndex(1)
        f.addRow("Resolution", self.res_combo)
        f.addRow("Smoothing", self.smooth_combo)
        self.mesh_smooth_combo = self._reg("model.meshsmooth", QComboBox())
        fill_combo(self.mesh_smooth_combo, list(modelling.MESH_SMOOTHING))
        self.mesh_smooth_combo.setCurrentIndex(1)
        self.mesh_smooth_combo.setToolTip("Smooths the surface of the generated bodies (Taubin smoothing: the volume "
                                          "is kept and no point moves more than half a grid cell)")
        f.addRow("Mesh smoothing", self.mesh_smooth_combo)
        self.rbf_combo = self._reg("model.rbfmode", QComboBox())
        fill_combo(self.rbf_combo, [("Automatic (local for large data)", "auto"), ("Global (dense, thins the data)", "global"),
                                    ("Local (partition of unity)", "local")])
        self.rbf_combo.setToolTip("Global: one dense RBF system, the data are thinned to a few hundred / thousand points. "
                                  "Local: the data are split into overlapping patches solved separately and blended - "
                                  "tens of thousands of points can be used without thinning them hard. Automatic uses "
                                  "the local solver above about 1,500 control points.")
        f.addRow("RBF solver", self.rbf_combo)
        for combo in (self.smooth_combo, self.rbf_combo):        # long items must not widen the left panel
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(8)
        lay.addWidget(box)
        lay.addWidget(self._page_clip_models())
        lay.addWidget(self._page_interpretation())
        lay.addWidget(self._page_structures())
        lay.addWidget(self._page_faults())
        return w

    def _page_charts(self):
        inner = Accordion(exclusive=True, sub=True)
        # basic stats
        w = QWidget()
        f = QFormLayout(w)
        self.bs_layer = self._reg("bs.layer", LayerCombo(prefer="assay"))
        self.bs_field = self._reg("bs.field", FieldCombo(self.bs_layer, "assay", numeric_only=True))
        self.bs_cut = self._reg("bs.cut", make_spin(0, 1e12, 10000.0))
        self.bs_mode = self._reg("bs.mode", QComboBox())
        fill_combo(self.bs_mode, ["cap", "exclude"])
        self.bs_mode.setToolTip("cap = values above Top Cut are replaced by the limit; exclude = they are dropped")
        self.bs_source = self._reg("bs.source", QComboBox())
        fill_combo(self.bs_source, ["QGIS table", "Block model"])
        self.bs_battr = QComboBox()
        f.addRow("Source", self.bs_source)
        f.addRow("Table", self._layer_row(self.bs_layer))
        f.addRow("Field", self.bs_field)
        f.addRow("Block attribute", self.bs_battr)
        f.addRow("Top Cut", self.bs_cut)
        f.addRow("Top Cut mode", self.bs_mode)
        f.addRow(self._btn("Show Stats", self.on_show_stats))
        inner.addItem(w, "Basic Stats")
        # histogram
        w = QWidget()
        f = QFormLayout(w)
        self.h_layer = self._reg("hist.layer", LayerCombo(prefer="assay"))
        self.h_field = self._reg("hist.field", FieldCombo(self.h_layer, "assay", numeric_only=True))
        self.h_bins = self._reg("hist.bins", QSpinBox())
        self.h_bins.setRange(1, 500)
        self.h_bins.setValue(20)
        self.h_cut = self._reg("hist.cut", make_spin(0, 1e12, 10000.0))
        self.h_min = self._reg("hist.min", make_spin(-1e9, 1e12, -1e9))
        self.h_min.setSpecialValueText("none")
        self.h_source = self._reg("hist.source", QComboBox())
        fill_combo(self.h_source, ["QGIS table", "Block model"])
        self.h_battr = QComboBox()
        f.addRow("Source", self.h_source)
        f.addRow("Table", self._layer_row(self.h_layer))
        f.addRow("Field", self.h_field)
        f.addRow("Block attribute", self.h_battr)
        f.addRow("N of Bins", self.h_bins)
        f.addRow("Top Cut", self.h_cut)
        f.addRow("Min", self.h_min)
        f.addRow(self._btn("Plot Histogram", self.on_histogram))
        inner.addItem(w, "Histogram")
        # scatter
        w = QWidget()
        f = QFormLayout(w)
        self.sc_layer = self._reg("scatter.layer", LayerCombo(prefer="assay"))
        self.sc_x = self._reg("scatter.x", FieldCombo(self.sc_layer, "from", numeric_only=True))
        self.sc_y = self._reg("scatter.y", FieldCombo(self.sc_layer, "assay", numeric_only=True))
        f.addRow("Table", self._layer_row(self.sc_layer))
        f.addRow("Field X", self.sc_x)
        f.addRow("Field Y", self.sc_y)
        f.addRow(self._btn("Plot Scatter", self.on_scatter))
        inner.addItem(w, "Scatter Plot")
        self._chart_extra_pages(inner)
        return inner

    # ---------------------------------------------------------------- right
    def _build_top(self):
        """The two tool rows over the whole width of the window."""
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        top = FlowLayout()
        top.addWidget(self._icon_btn("save", self.on_save_config, "Save settings to JSON"))
        top.addWidget(self._icon_btn("open", self.on_load_config, "Load settings from JSON"))
        top.addWidget(self._icon_btn("brush", self.on_clear_3d, "Clear 3D - removes all objects from the 3D view"))
        for name, view, tip in (("view_top", "top", "Top view"), ("view_bottom", "bottom", "Bottom view"),
                                ("view_left", "left", "Left view"), ("view_right", "right", "Right view"),
                                ("view_iso", "iso", "Isometric view")):
            top.addWidget(self._icon_btn(name, lambda v=view: self.viewer.set_view(v), tip))
        top.addWidget(self._btn("Front", lambda: self.viewer.set_view("front"), "Front view"))
        top.addWidget(self._btn("Fit", lambda: self.viewer.fit(), "Fit the view to the scene"))
        self.sec_color = self._reg("section.color", ColorButton((220, 0, 0)))
        self.sec_color.setMinimumWidth(56)
        self.sec_depth = self._reg("section.depth", make_spin(0.0, 1e6, 250.0, 2, 10.0))
        self.sec_depth.setToolTip("Vertical extent of the section: bottom = lowest topography point along the trace - "
                                  "Section Depth")
        self.theme_combo = self._reg("ui.theme", QComboBox())
        fill_combo(self.theme_combo, ["Light", "Dark"])
        self.theme_combo.currentIndexChanged.connect(lambda _=0: self.on_theme(ctext(self.theme_combo)))
        self.bg_button = self._reg("ui.bg", ColorButton((225, 240, 248)))
        self.bg_button.setMinimumWidth(56)
        self.bg_button.colorChanged.connect(self._apply_bg)
        for text, widget in (("Section Color", self.sec_color), ("Section Depth", self.sec_depth),
                             ("Model background theme", self.theme_combo), ("Background Color", self.bg_button)):
            pair = QWidget()                                 # a label stays on the line of its control
            row = QHBoxLayout(pair)
            row.setContentsMargins(8, 0, 0, 0)
            row.addWidget(QLabel(text))
            row.addWidget(widget)
            top.addWidget(pair)
        lay.addLayout(top)
        lay.addWidget(self._build_view_bar())
        return w

    def _build_right(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)

        self.viewer = Viewer3D()
        self._view_bar_ready()
        self.viewer.digitized.connect(self.on_section_digitized)
        self.viewer.digitizingCancelled.connect(self._dig_cancelled)
        self.view2d = SectionView()
        self.view2d.pointPicked.connect(self._on_interp_point)
        self.view2d.lineFinished.connect(self._on_interp_line)
        self.chart = ChartCanvas()
        self.table = QTableWidget()
        self.table_title = mark_dynamic(QLabel(""))
        self.table_title.setTextFormat(Qt.TextFormat.PlainText)
        tw = QWidget()
        tl = QVBoxLayout(tw)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.addWidget(self.table_title)
        tl.addWidget(self.table, 1)
        w2 = QWidget()
        l2 = QVBoxLayout(w2)
        l2.setContentsMargins(0, 0, 0, 0)
        r = QHBoxLayout()
        r.addWidget(QLabel("Drillhole buffer (m)"))
        self.buffer_spin = self._reg("section.buffer", make_spin(0.1, 1e6, 30.0, 1, 5.0))
        self.buffer_spin.valueChanged.connect(lambda _=0: self._refresh_2d())
        r.addWidget(self.buffer_spin)
        r.addWidget(QLabel("Vert. exag."))
        self.vexag_spin = make_spin(0.1, 50.0, 1.0, 1, 0.5)
        self.vexag_spin.valueChanged.connect(self._set_vexag)
        r.addWidget(self.vexag_spin)
        r.addStretch(1)
        l2.addLayout(r)
        l2.addLayout(self._section_toolbar())
        l2.addLayout(self._interpretation_toolbar())
        l2.addWidget(self.view2d, 1)
        self.tabs = QTabWidget()
        self.tabs.addTab(self.viewer, "3D View")
        self.tabs.addTab(w2, "2D View")
        self.tabs.addTab(self.chart, "Charts")
        self.tabs.addTab(tw, "Tables")
        lay.addWidget(self.tabs, 1)

        self.layers_box = QWidget()
        bottom = QHBoxLayout(self.layers_box)
        bottom.setContentsMargins(0, 0, 0, 0)
        self.list3d = QListWidget()
        self.list3d.setMaximumHeight(90)
        self.list3d.setToolTip("3D layers - tick to show/hide, right-click for the menu")
        self.list3d.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list3d.customContextMenuRequested.connect(self._menu3d)
        self.list3d.itemChanged.connect(self._item3d_changed)
        self.list2d = QListWidget()
        self.list2d.setMaximumHeight(90)
        self.list2d.setToolTip("2D layers (sections) - click to show, right-click: export / remove")
        self.list2d.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list2d.customContextMenuRequested.connect(self._menu2d)
        self.list2d.currentRowChanged.connect(lambda _=0: self._refresh_2d())
        bottom.addWidget(self.list3d, 1)
        bottom.addWidget(self.list2d, 1)
        self.layers_box.setVisible(False)
        self.layers_check.toggled.connect(self.layers_box.setVisible)
        lay.addWidget(self.layers_box)
        return w

    # ================================================================ helpers
    def msg(self, text, level="Info", dialog=False):
        """Status line, message bar and log; dialog=True also opens a message window (errors of an action)."""
        text = tr_msg(text)
        self.status.setText(text)
        if not (level == "Success" and not self.show_success):
            try:
                self.iface.messageBar().pushMessage(LOG_TAG, html.escape(text), level=lvl(level),
                                                    duration=self.msg_duration)
            except Exception as exc:  # noqa: BLE001 - the message bar must not crash the plugin
                QgsMessageLog.logMessage("message bar failed: %s" % exc, LOG_TAG, lvl("Warning"))
        QgsMessageLog.logMessage(text, LOG_TAG, lvl(level))
        if dialog and self.error_dialogs:
            # after the current handler / task callback has returned: a dialog runs its own event loop
            QTimer.singleShot(0, lambda: self._message_box(text, level))

    def _message_box(self, text, level):
        if not self._alive or self._box_open:
            return
        critical = level == "Critical"
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Critical if critical else QMessageBox.Icon.Warning)
        box.setWindowTitle(tr("Error") if critical else tr("Warning"))
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(text)
        self._box_open = True
        try:
            box.exec()
        finally:
            self._box_open = False

    def _run(self, description, func, on_success, on_cancel=None):
        if self._task is not None:
            raise UserError("Another operation is running - wait for it or cancel it with the Cancel button.")
        description = tr(description)
        task = FuncTask(description, func, lambda r: self._task_ok(on_success, r), self._task_err, self._task_cancelled)
        task.progressChanged.connect(self._on_task_progress)
        self._task = task
        self._on_cancel = on_cancel
        self._task_description = description
        self._eta = EtaEstimator()
        self._status_at = 0.0
        self.left.setEnabled(False)
        self.progress.setValue(0)
        self.progress.show()
        self.btn_cancel.show()
        self.status.setText(description + " …")
        self.task_dialog.start(description)
        self._t0 = time.time()
        QgsApplication.taskManager().addTask(task)

    def _on_task_progress(self, value):
        """Progress bar and the status line with the estimated remaining time (updated twice a second)."""
        self.progress.setValue(int(value))
        now = time.time()
        eta = self._eta.update(value / 100.0, now)
        self.task_dialog.update_progress(value, eta)
        if now - self._status_at < 0.5 or self._task is None:
            return
        self._status_at = now
        text = "%s ... %d %%" % (self._task_description, int(value))
        if eta is not None:
            text += " - " + tr_msg("about %s left" % format_duration(eta))
        self.status.setText(text)

    def _task_end(self):
        self._task = None
        self._on_cancel = None
        self.left.setEnabled(True)
        self.progress.hide()
        self.btn_cancel.hide()
        self.task_dialog.finish()

    def shutdown(self):
        """Called by plugin.unload(): cancels the running task and disconnects signals so callbacks do not touch destroyed widgets."""
        self._alive = False
        task, self._task = self._task, None
        self.task_dialog.finish()
        if task is not None:
            with contextlib.suppress(RuntimeError):      # the C++ task object may no longer exist
                task.cancel()
        for combo in self.findChildren(LayerCombo):
            combo.disconnect_project()

    @guard
    def _task_ok(self, cb, result):
        if not self._alive:
            return
        self._task_end()
        call_guarded(self, cb, result)                 # an exception in a callback must not reach QGIS

    def _task_err(self, exc, tb):
        if not self._alive:
            return
        self._task_end()
        QgsMessageLog.logMessage(tb, LOG_TAG, lvl("Critical"))
        if isinstance(exc, (ValueError, UserError)):
            self.msg(str(exc), "Warning", dialog=True)
        else:
            self.msg("Computation failed: %s (details in Log Messages)" % exc, "Critical", dialog=True)

    def _task_cancelled(self):
        if not self._alive:
            return
        self._task_end()
        self.msg("Operation cancelled.", "Info")

    def _cancel_task(self):
        if self._task is not None:
            self._task.cancel()
            if self._on_cancel is not None:
                with contextlib.suppress(Exception):          # a QgsFeedback that is already finished
                    self._on_cancel()

    @staticmethod
    def _need(layer, what):
        if layer is None:
            raise UserError("Select a layer: %s." % what)
        return layer

    @staticmethod
    def _field(combo, what):
        name = combo.field_name()
        if not name:
            raise UserError("Select a field: %s." % what)
        return name

    def _read(self, layer, names, xy=None):
        """Rows [(values...)] from the layer; names may be <geometry X/Y/Z>.

        xy = (i, j): the positions of the X and Y columns. When the layer has another CRS than the project and the
        reprojection is switched on, these two columns are transformed to the project CRS."""
        geom_cols = {GEOM_X: 0, GEOM_Y: 1, GEOM_Z: 2}
        fields = layer.fields()
        idxs = [None if n in geom_cols else fields.lookupField(n) for n in names]
        for n, i in zip(names, idxs, strict=False):
            if i is not None and i < 0:
                raise UserError("Layer %s has no field %s." % (layer.name(), n))
        out = []
        for feat in layer.getFeatures():
            attrs = feat.attributes()
            geom = None
            row = []
            for n, i in zip(names, idxs, strict=False):
                if i is not None:
                    row.append(attrs[i])
                    continue
                if geom is None:
                    geom = ()
                    g = feat.geometry()
                    if g is not None and not g.isNull():
                        for pt in g.vertices():      # first vertex (point / multipoint / ...)
                            geom = (pt.x(), pt.y(), pt.z() if pt.is3D() else float("nan"))
                            break
                row.append(geom[geom_cols[n]] if geom else None)
            out.append(tuple(row))
        if xy is not None:
            fn = self._xy_transform_for(layer)
            if fn is not None:
                out, failed = crsrows.transform_rows(out, xy[0], xy[1], fn)
                if failed:
                    self.msg("%d points of %s could not be transformed to the project CRS and are skipped."
                             % (failed, layer.name()), "Warning")
        return out

    def _xy_transform_for(self, layer):
        """fn(x, y) -> project CRS for the coordinates of this layer, or None (same CRS, no CRS, switched off).

        Announces the reprojection once per layer (or warns when it is switched off). Raises UserError when QGIS cannot
        transform between the two coordinate systems."""
        pair = self._crs_differs(layer) if hasattr(layer, "crs") else None
        if pair is None:
            return None
        key = (layer.id(), pair[0].authid(), pair[1].authid(), self.crs_reproject.isChecked())
        first = key not in self._crs_announced
        if not self.crs_reproject.isChecked():
            if first:
                self.msg("CRS %s of %s differs from the project CRS %s (coordinates are not transformed - switch on "
                         "'Reproject inputs' in the Data card)." % (pair[0].authid(), layer.name(), pair[1].authid()),
                         "Warning")
                self._crs_announced.add(key)
            return None
        prj = QgsProject.instance()
        try:
            fn = qgis_compat.make_xy_transform(pair[0], pair[1], prj.transformContext())
        except qgis_compat.QgisApiError as exc:
            raise UserError(str(exc)) from exc
        if first and fn is not None:
            self.msg("Layer %s: coordinates reprojected from %s to the project CRS %s." % (
                layer.name(), pair[0].authid(), pair[1].authid()), "Info")
            self._crs_announced.add(key)
        return fn

    def _read_column(self, layer, field):
        """Numeric values of a field; text results such as '<0.01' are converted by the detection settings."""
        policy = self._policy()
        out = []
        for (raw,) in self._read(layer, [field]):
            v = to_float(raw)
            if v is None:
                v = assaylib.parse_value(raw, policy)[0]
            if v is not None:
                out.append(v)
        return out

    # ================================================================ theme
    def on_theme(self, text):
        dark = text == "Dark"
        self.bg_button.blockSignals(True)
        self.bg_button.set_color(DARK_BG if dark else LIGHT_BG)
        self.bg_button.blockSignals(False)
        self.viewer.set_dark(dark)
        self._apply_bg()

    def _apply_bg(self, *_):
        dark = ctext(self.theme_combo) == "Dark"
        c = self.bg_button.color()
        self.viewer.set_background(c)
        self.viewer.set_dark(dark)
        self.view2d.set_theme(dark, c)
        self.chart.set_theme(dark, c)
        if self.set_remember_theme.isChecked():
            self._store("theme", ctext(self.theme_combo))
            self._store("bg_color", c.name())

    def _set_vexag(self, v):
        self.view2d.vexag = v
        self.view2d.scale = None
        self.view2d.update()

    # ================================================================ 3D list
    def _refresh_lists(self):
        self.list3d.blockSignals(True)
        self.list3d.clear()
        for o in self.viewer.objects:
            it = QListWidgetItem(tr_msg(o.name))
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if o.visible else Qt.CheckState.Unchecked)
            pm = QPixmap(12, 12)
            pm.fill(QColor(*o.color))
            it.setIcon(QIcon(pm))
            it.setData(Qt.ItemDataRole.UserRole, id(o))
            self.list3d.addItem(it)
        self.list3d.blockSignals(False)
        if hasattr(self, "bm_geo_src"):
            self._bm_refresh_sources()
        if hasattr(self, "clip_target"):
            self._clip_refresh()
        if hasattr(self, "mesh_combo"):
            self._mesh_refresh_combo()
        if hasattr(self, "clip_labels") and hasattr(self, "viewer"):
            self._clip_labels_refresh()
        self._data_schedule()

    def _obj_of(self, item):
        oid = item.data(Qt.ItemDataRole.UserRole)
        return next((o for o in self.viewer.objects if id(o) == oid), None)

    def _item3d_changed(self, item):
        o = self._obj_of(item)
        if o is not None:
            o.visible = item.checkState() == Qt.CheckState.Checked
            self.viewer._invalidate()

    @guard
    def _menu3d(self, pos):
        item = self.list3d.itemAt(pos)
        if item is None:
            return
        o = self._obj_of(item)
        m = QMenu(self)
        a_zoom = m.addAction("Zoom to")
        a_col = m.addAction("Change color…")
        a_exp = m.addAction("Export OBJ…") if o.tris else None
        a_rm = m.addAction("Remove")
        act = m.exec(self.list3d.mapToGlobal(pos))
        if act is None:
            return
        if act == a_rm:
            if o.group == "section":
                sec_name = next((sc.name for sc, ob in self.sections if ob is o), None)
                if sec_name:
                    self._drop_section(sec_name)       # 3D, 2D i evidence najednou
                    return
            self.viewer.remove_object(o)
            if o.group == "topography":
                self.topo = None
        elif act == a_zoom and o.bounds:
            b = o.bounds
            self.viewer.target = [(b[0] + b[1]) / 2, (b[2] + b[3]) / 2, (b[4] + b[5]) / 2]
            radius = 0.5 * math.sqrt((b[1] - b[0]) ** 2 + (b[3] - b[2]) ** 2 + (b[5] - b[4]) ** 2)
            self.viewer.dist = max(1e-3, radius) / math.sin(FOV / 2) * 1.1
            self.viewer._invalidate()
        elif act == a_col:
            c = QgsColorDialog.getColor(QColor(*o.color), self, "Select Color", False)
            if c.isValid():
                o.color = (c.red(), c.green(), c.blue())
                self.viewer._invalidate()
        elif a_exp is not None and act == a_exp:
            path, _ = QFileDialog.getSaveFileName(self, tr("Export OBJ"), self._start_path(o.name + ".obj"),
                                                  "Wavefront OBJ (*.obj)")
            if path:
                with file_errors():
                    write_obj(path, o.verts, o.tris, o.name)
                self.msg("Exported: " + path, "Success")
        self._refresh_lists()

    def _add_object(self, obj, fit=False):
        self.viewer.add_object(obj, fit=fit)
        self._refresh_lists()

    # ================================================================ topography
    @guard
    def on_generate_topo(self):
        layer = self._need(self.topo_layer.layer(), "Topography (DEM, point cloud or point table)")
        cells = self.topo_cells.value()
        if isinstance(layer, QgsRasterLayer):
            self._topo_done((self._topo_from_raster(layer, cells, self._xy_transform_for(layer)), 0))
            return
        if isinstance(layer, QgsPointCloudLayer):
            self._topo_from_pointcloud(layer, cells)
            return
        pts, skipped = self._points_from_table(layer)

        def work(progress, cancelled):
            return Topography.from_points(pts, cells, progress=progress, cancelled=cancelled), skipped

        self._run("Generating topography", work, self._topo_done)

    def _points_from_table(self, layer):
        fx, fy, fz = (self._field(self.topo_x, "X"), self._field(self.topo_y, "Y"), self._field(self.topo_z, "Z"))
        rows = self._read(layer, [fx, fy, fz], xy=(0, 1))
        pts = []
        for r in rows:
            v = [to_float(c) for c in r]
            if None not in v:
                pts.append(tuple(v))
        if len(pts) < 3:
            raise UserError("Topography: only %d valid points found (X, Y, Z must be numeric fields). "
                            "Check the field types (for CSV enable \"Detect field types\")." % len(pts))
        return pts, len(rows) - len(pts)

    def _topo_from_raster(self, layer, cells, fn=None):
        """The DEM as a Topography grid. With fn (the transformation to the project CRS) the grid is laid in the project
        CRS and every node is looked up in the raster (it is not resampled by GDAL)."""
        if fn is not None:
            return self._topo_from_raster_reprojected(layer, cells, fn)
        ext = layer.extent()
        w, h = ext.width(), ext.height()
        if w <= 0 or h <= 0:
            raise UserError("The DEM has an empty extent.")
        if w >= h:
            nx, ny = cells, max(2, int(round(cells * h / w)))
        else:
            nx, ny = max(2, int(round(cells * w / h))), cells
        block = layer.dataProvider().block(1, ext, nx, ny)
        if block is None or not block.isValid():
            raise UserError("Could not read data from the DEM (band 1).")
        z = [float("nan")] * (nx * ny)
        for r in range(ny):
            base = (ny - 1 - r) * nx                   # raster row 0 is at the top, in the topography at the bottom
            for c in range(nx):
                if not block.isNoData(r, c):
                    v = block.value(r, c)
                    if math.isfinite(v):
                        z[base + c] = v
        dx, dy = w / nx, h / ny
        try:
            return Topography.from_grid(ext.xMinimum() + dx / 2, ext.yMinimum() + dy / 2, dx, dy, nx, ny, z)
        except ValueError as exc:
            raise UserError(str(exc)) from exc

    def _topo_from_raster_reprojected(self, layer, cells, fn):
        try:
            box = fn.transform.transformBoundingBox(layer.extent())
            to_source = qgis_compat.reverse_xy(fn)
            sample = qgis_compat.raster_sampler(layer)
            x0, y0, dx, dy, nx, ny, z = crsrows.reproject_grid(
                (box.xMinimum(), box.xMaximum(), box.yMinimum(), box.yMaximum()), cells, to_source, sample)
            return Topography.from_grid(x0, y0, dx, dy, nx, ny, z)
        except (ValueError, qgis_compat.QgisApiError) as exc:
            raise UserError(str(exc)) from exc

    def _topo_from_pointcloud(self, layer, cells):
        """Point cloud -> topography: QgsPointCloudLayerExporter fills a memory layer in the background (it can be
        cancelled), the points are read in the main thread and the surface is computed in a second task."""
        fn = self._xy_transform_for(layer)
        try:
            exporter = qgis_compat.prepare_pointcloud_export(layer, self.topo_maxpts.value())
        except qgis_compat.QgisApiError as exc:
            raise UserError(tr_msg(str(exc))) from exc
        feedback = QgsFeedback()

        def export(progress, cancelled):
            qgis_compat.run_pointcloud_export(exporter, feedback)
            return True

        def exported(_):
            try:
                pts, skipped = qgis_compat.layer_points(qgis_compat.take_pointcloud_layer(exporter), fn)
            except qgis_compat.QgisApiError as exc:
                raise UserError(tr_msg(str(exc))) from exc
            if len(pts) < 3:
                raise UserError("The point cloud contains no usable 3D points (wait until the layer indexing "
                                "finishes, or convert it to a DEM).")

            def surface(progress, cancelled):
                return Topography.from_points(pts, cells, progress=progress, cancelled=cancelled), skipped

            self._run("Generating topography", surface, self._topo_done)

        self._run("Reading the point cloud", export, exported, on_cancel=feedback.cancel)

    def _topo_done(self, res):
        topo, skipped = res
        self.topo = topo
        self.viewer.remove_group("topography")
        v, t = topo.to_mesh()
        step = int(math.ceil(math.sqrt(len(t) / 3000.0))) if len(t) > 3000 else 1
        lod = topo.to_mesh(step) if step > 1 else None       # coarse mesh for smooth rotation
        self._add_object(SceneObject("Topography", "topography", v, t, color=self.topo_color.rgb(), pickable=True,
                                     lod=lod), fit=True)
        extra = tr_msg(" (%d rows with invalid values skipped)" % skipped) if skipped else ""
        self.msg("Topography created: %d x %d nodes%s." % (topo.nx, topo.ny, extra), "Success")
        self._data_schedule()
        self.tabs.setCurrentIndex(0)

    # ================================================================ sections
    @guard
    def on_create_section(self):
        if self.viewer.is_digitizing():
            self.viewer.cancel_digitizing()
            return
        if not any(o.pickable for o in self.viewer.objects):
            self.msg("There is no surface to snap to in 3D yet - points will be placed on a horizontal plane. "
                     "Create the topography first.", "Warning")
        self.tabs.setCurrentIndex(0)
        set_text(self.btn_section, "Cancel digitizing")
        self.viewer.start_digitizing()
        self.viewer.setFocus()
        self.status.setText(tr_msg("Section digitising: click in the 3D view; right click or Enter = finish."))

    def _dig_cancelled(self):
        set_text(self.btn_section, "Create Section")
        self.status.setText(tr_msg("Section digitising finished."))

    @guard
    def on_section_digitized(self, pts):
        set_text(self.btn_section, "Create Section")
        self._register_section(pts)

    def _register_section(self, pts):
        """Builds a section along `pts`, adds it to the 3D scene and the 2D list and shows it."""
        n = len(self.sections) + 1
        while any(s.name == "Section %d" % n for s, _ in self.sections):
            n += 1
        sec = build_section("Section %d" % n, pts, self.sec_depth.value(), self.sec_color.rgb(), self.topo)
        v, t = sec.mesh()
        obj = SceneObject(sec.name, "section", v, t, color=sec.color, opacity=0.9)
        self.sections.append((sec, obj))
        self._add_object(obj)
        it = QListWidgetItem(sec.name)
        it.setData(Qt.ItemDataRole.UserRole, sec.name)
        self.list2d.addItem(it)
        self.list2d.setCurrentItem(it)
        self.msg("%s created (length %.1f m, %d bends)." % (sec.name, sec.length, len(sec.bends)), "Success")

    def _drop_section(self, name, remove_3d=True, remove_2d=True):
        """Removes the section everywhere it is registered (3D scene, 2D list, self.sections)."""
        for sec, obj in list(self.sections):
            if sec.name != name:
                continue
            if remove_3d:
                self.viewer.remove_object(obj)
            if remove_2d:
                self.sections.remove((sec, obj))
                for i in range(self.list2d.count()):
                    if self.list2d.item(i).data(Qt.ItemDataRole.UserRole) == name:
                        self.list2d.takeItem(i)
                        break
        self._refresh_lists()
        self._refresh_2d()

    def _current_section(self):
        row = self.list2d.currentRow()
        name = self.list2d.item(row).data(Qt.ItemDataRole.UserRole) if row >= 0 else None
        return next((s for s, _ in self.sections if s.name == name), None)

    def _refresh_2d(self):
        sec = self._current_section()
        if sec is None:
            self.view2d.clear()
            return
        prof = sec.drill_profile(self.plot_segs, self.buffer_spin.value()) if self.plot_segs else []
        self._apply_2d_options()
        self.view2d.interp = self._interp_for_view(sec)
        bodies = self._section_bodies(sec) if self.chk_bodies.isChecked() else []
        self.view2d.set_section(sec, prof, self._bm_rects_for(sec), bodies, self._section_ties(sec))

    @guard
    def _menu2d(self, pos):
        item = self.list2d.itemAt(pos)
        if item is None:
            return
        name = item.data(Qt.ItemDataRole.UserRole)
        m = QMenu(self)
        a_png = m.addAction("Export PNG…")
        a_svg = m.addAction("Export SVG…")
        a_pdf = m.addAction("Export PDF…")
        a_map = m.addAction("Add to QGIS Map…")
        a_csv = m.addAction("Export profile CSV…")
        a_rm = m.addAction("Remove")
        act = m.exec(self.list2d.mapToGlobal(pos))
        sec = next((s for s, _ in self.sections if s.name == name), None)
        if act is None or sec is None:
            return
        if act == a_rm:
            self._drop_section(name)              # also removes the 3D object of the section
        elif act == a_svg:
            self.on_export_section_vector("svg", sec)
        elif act == a_pdf:
            self.on_export_section_vector("pdf", sec)
        elif act == a_map:
            self.on_section_to_map(sec)
        elif act == a_png:
            self.list2d.setCurrentItem(item)
            self._refresh_2d()
            path, _ = QFileDialog.getSaveFileName(self, tr("Export PNG"), self._start_path(name + ".png"), "PNG (*.png)")
            if path:
                if not self.view2d.grab().save(path):
                    raise UserError("The file cannot be written: %s" % path)
                self.msg("Exported: " + path, "Success")
        elif act == a_csv:
            path, _ = QFileDialog.getSaveFileName(self, tr("Export CSV"), self._start_path(name + ".csv"), "CSV (*.csv)")
            if path:
                with file_errors(), open(path, "w", newline="", encoding="utf-8") as fh:
                    fh.write(sec.profile_csv())
                self.msg("Exported: " + path, "Success")

    # ================================================================ drillholes
    def _read_drill_tables(self):
        self._require_inputs()
        collar = self._need(self.collar_layer.layer(), "Collar")
        d = self._new_drill()
        d.load_collars(self._read_tipped(collar, [self._field(self.c_id, "Collar HoleID"),
                                                  self._field(self.c_x, "Collar X"), self._field(self.c_y, "Collar Y"),
                                                  self._field(self.c_z, "Collar Z")], (False, True, True, True),
                                         xy=(1, 2)))
        if not d.collars:
            raise UserError("Collar: no valid row. Check the field mapping and that the fields are numeric.")
        survey = self.survey_layer.layer()
        if survey is not None:
            d.load_survey(self._read_tipped(survey, [self._field(self.s_id, "Survey HoleID"),
                                                     self._field(self.s_depth, "Survey Depth"),
                                                     self._field(self.s_dip, "Survey Dip"),
                                                     self._field(self.s_az, "Survey Azimuth")],
                                            (False, True, True, True)))
        else:
            d.warnings.append("No Survey selected - all holes will be vertical.")
        geo = self.geo_layer.layer()
        if geo is not None:
            gfields = [self._field(self.g_id, "Geology HoleID"), self._field(self.g_from, "Geology From"),
                       self._field(self.g_to, "Geology To"), self._field(self.g_lith, "Lithology")]
            d.load_geology(self._read_tipped(geo, gfields, (False, True, True, False)))
        if self.assay_layer.layer() is not None:
            self._load_assay_table(d)
        return d

    @guard
    def on_get_data(self, then=None):
        d = self._read_drill_tables()
        neg = self.chk_dip.isChecked()

        def work(progress, cancelled):
            d.desurvey(neg, progress, cancelled)
            return d

        self._run("Downhole survey", work, lambda r: self._drill_done(r, then))

    def _drill_done(self, d, then):
        self.drill = d
        self.lith_colors.update({k: v for k, v in category_colors(d.lithologies).items() if k not in self.lith_colors})
        # chronology: keep the existing order, append new lithologies at the bottom
        keep = [self.chrono.item(i).text() for i in range(self.chrono.count())]
        self.chrono.clear()
        for lith in [x for x in keep if x in d.lithologies] + [x for x in d.lithologies if x not in keep]:
            self.chrono.addItem(lith)
        for i in range(self.chrono.count()):
            it = self.chrono.item(i)
            pm = QPixmap(12, 12)
            pm.fill(QColor(*self.lith_colors.get(it.text(), (150, 150, 150))))
            it.setIcon(QIcon(pm))
        self.lw_lith.clear()
        self.lw_lith.addItems(d.lithologies)
        self._assay_refresh_active()
        txt = tr_msg("Get Data: %d holes, %d geology and %d assay intervals (%d elements)." % (
            len(d.collars), len(d.geology), len(d.assays), len(d.analytes)))
        for w in d.warnings[:6]:
            QgsMessageLog.logMessage(tr_msg(w), LOG_TAG, lvl("Warning"))
        if d.warnings:
            txt += tr(" Warnings: ") + "; ".join(tr_msg(w) for w in d.warnings[:3]) + (" …" if len(d.warnings) > 3 else "")
        self.msg(txt, "Warning" if d.warnings else "Success")
        self._holes_refresh()
        self._contacts_refresh()
        self._interp_refresh_units()
        self._data_schedule()
        if then:
            then()

    @guard
    def on_plot_drillholes(self):
        if self.drill is None:
            self.on_get_data(then=self.on_plot_drillholes)
            return
        d = self.drill
        segs = []
        legend = None
        if self.chk_cat.isChecked():
            if not d.geology:
                raise UserError("Categoric: no geology table is loaded (Geology + Lithology field) - "
                                "press Get Data again after selecting them.")
            for p0, p1, lith in d.interval_segments(d.geology):
                segs.append((p0, p1, self.lith_colors.get(lith, (150, 150, 150))))
            legend = {"title": tr("Lithology"),
                      "items": [(name, self.lith_colors.get(name, (150, 150, 150))) for name in d.lithologies]}
        elif self.chk_num.isChecked():
            if not d.assays:
                raise UserError("Numeric: no assay table is loaded (Assay + Assay field) - "
                                "press Get Data again after selecting them.")
            vals = sorted(v for *_, v in d.assays)
            lo, hi = percentile(vals, 2), percentile(vals, 98)
            if hi <= lo:                       # the 2nd-98th percentiles coincide: use the full range
                lo, hi = vals[0], vals[-1]
            if hi <= lo:                       # all values equal
                hi = lo + 1.0
            for p0, p1, v in d.interval_segments(d.assays):
                segs.append((p0, p1, ramp_color((v - lo) / (hi - lo))))
            legend = {"title": "%s (2–98 %%)" % (d.assay_name or "Assay"), "range": (lo, hi)}
        else:
            for traj in d.trajectories.values():
                for a, b in zip(traj.points, traj.points[1:], strict=False):
                    segs.append((a, b, (130, 130, 130)))
        self.plot_segs = segs
        self.viewer.remove_group("drillholes")
        self._add_object(SceneObject("Drillholes", "drillholes", segs=segs, seg_width=3.0), fit=not self.viewer.objects)
        self.viewer.legend = legend
        show_names = self.chk_names.isChecked()
        self.viewer.labels = [(traj.collar, h) for h, traj in d.trajectories.items()] if show_names else []
        self.viewer._invalidate()
        self._refresh_2d()
        self.tabs.setCurrentIndex(0)
        self.msg("Plotted %d hole segments." % len(segs), "Success")

    @guard
    def on_view_table(self, layer_combo):
        layer = self._need(layer_combo.layer(), "table")
        names = [f.name() for f in layer.fields()]
        self.table.clear()
        self.table.setColumnCount(len(names))
        self.table.setHorizontalHeaderLabels(names)
        limit = max(200, min(5000, 100000 // max(1, len(names))))   # at most ~100,000 cells
        rows = []
        for i, feat in enumerate(layer.getFeatures()):
            if i >= limit:
                break
            rows.append([feat.attribute(n) for n in names])
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, v in enumerate(row):
                self.table.setItem(r, c, QTableWidgetItem("" if v is None or str(v) == "NULL" else str(v)))
        self.table.setUpdatesEnabled(True)
        note = tr_msg(", showing the first %d" % limit) if layer.featureCount() > limit else ""
        self.table_title.setText(tr_msg("Table: %s (%d rows%s)" % (layer.name(), len(rows), note)))
        self.tabs.setCurrentIndex(3)

    # ================================================================ wireframing
    def _require_drill(self):
        if self.drill is None or not self.drill.trajectories:
            if self.collar_layer.layer() is None:
                raise UserError("No input data were imported: load data first (the Data card), or use the layers of "
                                "the project.")
            raise UserError("Load the drillhole data first with the Get Data button (Drillholes).")
        return self.drill

    def _model_common(self):
        d = self._require_drill()
        topo = self.topo
        topo_fn = modelling.make_topo_fn(topo, [c[2] for c in d.collars.values()])
        ztop = topo.bounds()[5] if topo else None
        return d, topo_fn, ztop

    def _show_bodies(self, group, bodies, warns, colors=None, opacity=1.0):
        if group in ("model", "gradeshell"):
            self.viewer.remove_group(group)
            self._refresh_lists()
        if group == "lithology":                       # a new body replaces the one with the same name
            for old in [o for o in self.viewer.objects if o.group == group and o.name in {b[0] for b in bodies}]:
                self.viewer.remove_object(old)
        for i, (name, v, t) in enumerate(bodies):
            col = (colors or {}).get(name) or PALETTE[i % len(PALETTE)]
            self._add_object(SceneObject(name, group, v, t, color=col, opacity=opacity, pickable=True, smooth=True))
        self.viewer.fit()
        for note in accel.pop_notes():
            QgsMessageLog.logMessage(note, LOG_TAG, lvl("Warning"))
        txt = tr_msg("Created %d bodies (%.1f s, %s)." % (len(bodies), time.time() - self._t0, tr(accel.engine_name())))
        if warns:
            txt += " " + " ".join(tr_msg(w) for w in warns[:3])
        self.msg(txt, "Warning" if warns else "Success")
        self.tabs.setCurrentIndex(0)

    @guard
    def on_build_model(self):
        d, topo_fn, ztop = self._model_common()
        order = [self.chrono.item(i).text() for i in range(self.chrono.count())]
        if len(order) < 2:
            raise UserError("The chronology contains fewer than two lithologies - load Geology and press Get Data.")
        res, smooth = ctext(self.res_combo), self.smooth_combo.currentData()
        mesh_smooth = modelling.MESH_SMOOTHING[ctext(self.mesh_smooth_combo)]
        rbf_mode = self.rbf_combo.currentData() or "auto"
        controls = self._interp_controls(order)
        structures, weight = self._structures(d.bounds())
        faults = self._model_faults()
        types = self._contact_model(order)
        extension = self.ct_extension.value()

        def work(progress, cancelled):
            b = d.bounds()
            if types is not None:
                return contacts.build_model(contacts.hole_logs(d), order, types, b, topo_fn, ztop, res, smooth,
                                            progress, cancelled, mesh_smooth, controls, rbf_mode, structures, weight,
                                            faults, extension)
            diag = math.sqrt((b[1] - b[0]) ** 2 + (b[3] - b[2]) ** 2 + (b[5] - b[4]) ** 2)
            samples = d.sample_geology(max(0.5, diag / 150.0), allowed=set(order))
            return modelling.build_stratigraphic_model(samples, order, b, topo_fn, ztop, res, smooth,
                                                       progress, cancelled, mesh_smooth, controls, rbf_mode,
                                                       structures, weight, faults)

        self._run("Building geological model", work, lambda r: self._show_bodies(
            "model", r[0], r[1], colors=self.lith_colors))

    @guard
    def on_model_lithology(self):
        d, topo_fn, ztop = self._model_common()
        lith = self.lw_lith.currentText()
        if not lith:
            raise UserError("No lithology - load Geology and press Get Data.")
        smooth = 1e-4 if ctext(self.lw_type) == "Vein" else 1e-3
        res = ctext(self.res_combo)
        mesh_smooth = modelling.MESH_SMOOTHING[ctext(self.mesh_smooth_combo)]
        rbf_mode = self.rbf_combo.currentData() or "auto"
        extra = self._interp_body_extra(lith, d.bounds())
        structures, weight = self._structures(d.bounds())
        faults = self._model_faults()
        order, types = self._order(), None
        if self.unit_types.get(lith) in contacts.CROSS_CUTTING:      # a vein or an intrusion is built as such
            types, controls = dict(self.unit_types), self._interp_controls(order)
            extension = self.ct_extension.value()

        def work(progress, cancelled):
            b = d.bounds()
            if types is not None:
                return contacts.build_model(contacts.hole_logs(d), order, types, b, topo_fn, ztop, res, smooth,
                                            progress, cancelled, mesh_smooth, controls, rbf_mode, structures, weight,
                                            faults, extension, only=lith)
            diag = math.sqrt((b[1] - b[0]) ** 2 + (b[3] - b[2]) ** 2 + (b[5] - b[4]) ** 2)
            items = [(p, name == lith) for p, name in d.sample_geology(max(0.5, diag / 150.0))]
            return modelling.build_indicator_bodies(items, [(lith, lambda t: 1.0 if t else -1.0)], b, topo_fn, ztop,
                                                    res, smooth, progress, cancelled, mesh_smooth, extra, rbf_mode,
                                                    structures, weight, faults)

        self._run("Modelling lithology", work, lambda r: self._show_bodies("lithology", r[0], r[1],
                                                                           colors=self.lith_colors))

    @guard
    def on_grade_shells(self):
        d, topo_fn, ztop = self._model_common()
        self._need(self.assay_layer.layer(), "Assay")
        field = self._field(self.gs_grade, "Grade")
        lo, hi, step = self.gs_min.value(), self.gs_max.value(), self.gs_int.value()
        if hi < lo:
            raise UserError("Grade Shells: Max is smaller than Min.")
        if not step > 0:
            raise UserError("Grade Shells: Interval must be positive.")
        ths = []
        v = lo
        while v <= hi + 1e-12 and len(ths) < 12:
            ths.append(v)
            v += step
        res = ctext(self.res_combo)
        mesh_smooth = modelling.MESH_SMOOTHING[ctext(self.mesh_smooth_combo)]
        rbf_mode = self.rbf_combo.currentData() or "auto"
        intervals = self._ensure_analyte(d, field)
        values = [v for *_, v in intervals]
        if not any(min(values) < t <= max(values) for t in ths):
            raise UserError("Grade Shells: no threshold (%g ... %g) lies within the data range %g ... %g."
                            % (ths[0], ths[-1], min(values), max(values)))

        def work(progress, cancelled):
            items = d.sample_assays(intervals)
            spec = [("Grade ≥ %g" % t, partial(_label_ge, t)) for t in ths]
            return modelling.build_indicator_bodies(items, spec, d.bounds(), topo_fn, ztop, res, 1e-3,
                                                    progress, cancelled, mesh_smooth, None, rbf_mode)

        def done(r):
            bodies, warns = r
            cols = {n: ramp_color(i / max(1, len(bodies) - 1)) for i, (n, _, _) in enumerate(bodies)}
            self._show_bodies("gradeshell", bodies, warns, colors=cols, opacity=0.55)

        self._run("Generating grade shells", work, done)

    def on_browse_dxf(self):
        flt = ";;".join([tr("Wireframes") + " (*.dxf *.obj *.stl *.ply)", "DXF (*.dxf)", "OBJ (*.obj)", "STL (*.stl)",
                         "PLY (*.ply)", tr("All files") + " (*)"])
        path, _ = QFileDialog.getOpenFileName(self, tr("Wireframe"), self._start_dir(), flt)
        if path:
            self._remember_dir(path)
            self.wf_path.setText(path)
            if not self.wf_name.text():
                self.wf_name.setText(os.path.splitext(os.path.basename(path))[0])

    @guard
    def on_import_wireframe(self):
        path = self.wf_path.text().strip()
        if not path:
            raise UserError("Choose a wireframe file first.")
        if not os.path.isfile(path):
            raise UserError("The wireframe file does not exist: %r" % path)
        name = self.wf_name.text().strip() or os.path.splitext(os.path.basename(path))[0]

        def work(progress, cancelled):
            return meshio.read_mesh(path, progress, cancelled)

        def done(res):
            for w in res.warnings:
                self.msg(w, "Warning")
            idx = sum(1 for o in self.viewer.objects if o.group == "wireframe")
            col = PALETTE[(idx + 3) % len(PALETTE)]
            segs = [(a, b, col) for pl in res.polylines for a, b in zip(pl, pl[1:], strict=False)]
            if not res.triangles and not segs:
                raise UserError("The file contains no supported geometry.")
            self._add_object(SceneObject(name, "wireframe", res.vertices, res.triangles, segs=segs, color=col,
                                         seg_width=1.5, pickable=True), fit=True)
            self.msg("Wireframe \"%s\" imported: %d triangles, %d polylines. "
                     "Coordinates are used as they are (no CRS transformation)."
                     % (name, len(res.triangles), len(res.polylines)), "Success")
            self.tabs.setCurrentIndex(0)

        self._run("Importing wireframe", work, done)

    # ================================================================ charts
    def _stats_inputs(self, layer_combo, field_combo, source_combo, attr_combo):
        """(source name, field, values) from a QGIS table or from the active blocks of the block model."""
        if ctext(source_combo) == "Block model":
            field = ctext(attr_combo)
            if not field:
                raise UserError("Choose a block attribute (create and estimate the block model first).")
            vals = self._bm_column_values(field)
            name = "Block Model"
        else:
            layer = self._need(layer_combo.layer(), "Table")
            field = self._field(field_combo, "Field")
            vals = self._read_column(layer, field)
            name = layer.name()
        if not vals:
            raise UserError("Field %s has no numeric values." % field)
        return name, field, vals

    @guard
    def on_show_stats(self):
        source, field, vals = self._stats_inputs(self.bs_layer, self.bs_field, self.bs_source, self.bs_battr)
        cut = self.bs_cut.value()
        s = stats.describe(vals, cut, ctext(self.bs_mode))
        self.table.clear()
        self.table.setColumnCount(2)
        self.table.setHorizontalHeaderLabels([tr("index"), field])
        self.table.setRowCount(len(s))
        for r, (k, v) in enumerate(s.items()):
            self.table.setItem(r, 0, QTableWidgetItem(tr(k)))
            self.table.setItem(r, 1, QTableWidgetItem(repr(v)))
        self.table_title.setText(tr_msg("Basic Stats - %s.%s (Top Cut %g, %s)" % (tr(source), field, cut,
                                                                                  tr(ctext(self.bs_mode)))))
        self.tabs.setCurrentIndex(3)

    @guard
    def on_histogram(self):
        source, field, vals = self._stats_inputs(self.h_layer, self.h_field, self.h_source, self.h_battr)
        vmin = None if self.h_min.value() <= self.h_min.minimum() else self.h_min.value()
        edges, counts = stats.histogram(vals, self.h_bins.value(), self.h_cut.value(), vmin)
        title = tr_msg("Histogram - %s.%s (Top Cut %g)" % (tr(source), field, self.h_cut.value()))
        self.chart.set_histogram(edges, counts, field, title)
        self.tabs.setCurrentIndex(2)

    @guard
    def on_scatter(self):
        layer = self._need(self.sc_layer.layer(), "Table")
        fx, fy = self._field(self.sc_x, "Field X"), self._field(self.sc_y, "Field Y")
        xs, ys = [], []
        for a, b in self._read(layer, [fx, fy]):
            a, b = to_float(a), to_float(b)
            if a is not None and b is not None:
                xs.append(a)
                ys.append(b)
        if len(xs) < 2:
            raise UserError("Scatter Plot: fewer than two valid points.")
        self.chart.set_scatter(xs, ys, stats.linear_fit(xs, ys), fx, fy)
        self.tabs.setCurrentIndex(2)

    # ================================================================ other
    @guard
    def on_clear_3d(self):
        if QMessageBox.question(self, tr("Clear 3D"), tr("Remove all objects from the 3D view "
                                                         "(including sections and their 2D previews)?")) != QMessageBox.StandardButton.Yes:
            return
        self.viewer.clear()
        self.topo = None
        self.plot_segs = []
        self.sections = []
        self.list2d.clear()
        self._refresh_lists()
        self._refresh_2d()

    def _config_dict(self):
        chrono = [self.chrono.item(i).text() for i in range(self.chrono.count())]
        cfg = {"version": 1, "widgets": {}, "chronology": chrono,
               "lith_colors": {k: list(v) for k, v in self.lith_colors.items()},
               "bookmarks": dict(self.bookmarks), "interpretations": list(self.interpretations),
               "faults": list(self.faults), "contact_types": dict(self.unit_types)}
        for k, w in self._persist.items():
            if isinstance(w, LayerCombo):
                cfg["widgets"][k] = w.layer_name()
            elif isinstance(w, FieldCombo):
                cfg["widgets"][k] = w.field_name()
            elif isinstance(w, ColorButton):
                cfg["widgets"][k] = w.color().name()
            elif isinstance(w, QComboBox):
                cfg["widgets"][k] = ctext(w)
            elif isinstance(w, QLineEdit):
                cfg["widgets"][k] = w.text()
            elif isinstance(w, QCheckBox):
                cfg["widgets"][k] = w.isChecked()
            elif isinstance(w, (QDoubleSpinBox, QSpinBox)):
                cfg["widgets"][k] = w.value()
        return cfg

    @guard
    def on_save_config(self):
        path, _ = QFileDialog.getSaveFileName(self, tr("Save settings"), self._start_path("implicit_modeller.json"),
                                              "JSON (*.json)")
        if path:
            with file_errors(), open(path, "w", encoding="utf-8") as fh:
                json.dump(self._config_dict(), fh, indent=2, ensure_ascii=False)
            self.msg("Settings saved: " + path, "Success")

    @guard
    def on_load_config(self):
        path, _ = QFileDialog.getOpenFileName(self, tr("Load settings"), self._start_dir(), "JSON (*.json)")
        if not path:
            return
        try:
            with open(path, encoding="utf-8") as fh:
                text = fh.read(MAX_CONFIG_BYTES + 1)             # bounded read: a wrong, huge file is refused
            if len(text) > MAX_CONFIG_BYTES:
                raise UserError("The settings file is too large (over %d MB) - this is not a settings file."
                                % (MAX_CONFIG_BYTES // 1024 // 1024))
            cfg = json.loads(text)
        except (OSError, ValueError) as exc:
            raise UserError("The settings file cannot be read: %s" % exc) from exc
        if not isinstance(cfg, dict) or not isinstance(cfg.get("widgets", {}), dict):
            raise UserError("The file does not belong to the Implicit Modeller plugin (unexpected structure).")
        wd = cfg.get("widgets", {})
        skipped = []

        def apply(key, w, v):
            try:
                if isinstance(w, (LayerCombo, FieldCombo)):
                    if not isinstance(v, str) or not w.set_by_name(v):
                        raise ValueError
                elif isinstance(w, ColorButton):
                    c = QColor(str(v))
                    if not c.isValid():
                        raise ValueError
                    w.set_color(c)
                elif isinstance(w, QComboBox):
                    if not select_value(w, str(v)):
                        raise ValueError
                elif isinstance(w, QLineEdit):
                    if not isinstance(v, str):
                        raise ValueError
                    w.setText(v[:200])
                elif isinstance(w, QCheckBox):
                    w.setChecked(bool(v))
                elif isinstance(w, (QDoubleSpinBox, QSpinBox)):
                    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                        raise ValueError
                    w.setValue(v)
            except (ValueError, TypeError):
                skipped.append(key)

        # layers first (they fill the fields), then fields, then the rest
        for stage in (0, 1, 2):
            for key, w in self._persist.items():
                if key not in wd:
                    continue
                st = 0 if isinstance(w, LayerCombo) else 1 if isinstance(w, FieldCombo) else 2
                if st == stage:
                    apply(key, w, wd[key])
        colors = cfg.get("lith_colors", {})
        if isinstance(colors, dict):
            for k, v in colors.items():
                is_rgb = isinstance(v, (list, tuple)) and len(v) == 3 and all(
                    isinstance(c, int) and not isinstance(c, bool) and 0 <= c <= 255 for c in v)
                if is_rgb:
                    self.lith_colors[str(k)] = tuple(v)
        saved_faults = faultlib.clean_faults(cfg.get("faults", []))
        saved_types = contacts.clean_types(cfg.get("contact_types", {}))
        saved_interp = interpretation.clean_items(cfg.get("interpretations", []))
        if saved_interp:
            known = {i["id"] for i in self.interpretations}
            for item in saved_interp:
                if item["id"] in known:
                    item["id"] = interpretation.next_id(self.interpretations)
                self.interpretations.append(item)
            self._interp_changed()
        if saved_types:
            self._set_unit_types(saved_types)
        else:
            self._contacts_refresh()
        if saved_faults:
            self.faults = saved_faults
            self._faults_changed()
        saved_views = viewstate.clean_bookmarks(cfg.get("bookmarks", {}))
        if saved_views:
            self.bookmarks.update(saved_views)
            self._bookmarks_store()
            self._bookmark_items()
        chrono = cfg.get("chronology", [])
        names = [n for n in chrono if isinstance(n, str) and n.strip()] if isinstance(chrono, list) else []
        if names:                                   # an empty or damaged list keeps the current chronology
            self.chrono.clear()
            for name in names:
                self.chrono.addItem(name)
        text = "Settings loaded (layers are looked up by name)."
        if skipped:
            text += " Could not set: %s." % ", ".join(skipped[:6])
        self.msg(text, "Warning" if skipped else "Success")
