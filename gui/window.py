"""Samostatné okno pluginu Implicit Modeller (podobně jako nativní 3D mapové okno QGIS)."""
import contextlib
import functools
import html
import json
import math
import os
import time
import traceback
from functools import partial

from qgis.core import Qgis, QgsApplication, QgsMessageLog, QgsPointCloudLayer, QgsProject, QgsRasterLayer
from qgis.PyQt.QtCore import QSize, Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor, QIcon, QPixmap
from qgis.PyQt.QtWidgets import (QAbstractItemView, QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox,
                                 QFileDialog, QFormLayout, QFrame, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                                 QListWidgetItem, QMainWindow, QMenu, QMessageBox, QProgressBar, QPushButton,
                                 QScrollArea, QSpinBox,
                                 QSplitter, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout,
                                 QWidget)

from ..core import accel
from ..core import dxf as dxf_mod
from ..core import modelling, stats
from ..core.drillholes import DrillholeData
from ..core.export import write_obj
from ..core.section import build_section
from ..core.topography import Topography
from ..core.util import PALETTE, Cancelled, category_colors, percentile, ramp_color, to_float
from .accordion import Accordion
from .icons import icon
from .tasks import FuncTask
from .viewer3d import FOV, SceneObject, Viewer3D
from .widgets import GEOM_X, GEOM_Y, GEOM_Z, ColorButton, FieldCombo, LayerCombo
from .widgets2d import ChartCanvas, SectionView

LOG_TAG = "Implicit Modeller"
LIGHT_BG = QColor(225, 240, 248)
DARK_BG = QColor(32, 34, 40)


def _lvl(name):
    return getattr(Qgis.MessageLevel, name)


def _label_ge(threshold, value):
    """Štítek indikátoru: +1 pro hodnotu ≥ prahu, jinak −1."""
    return 1.0 if value >= threshold else -1.0


class UserError(Exception):
    """Chyba vstupu, kterou má uživatel opravit (zobrazí se v message baru)."""


def guard(fn):
    @functools.wraps(fn)
    def wrapper(self, *a, **k):
        try:
            return fn(self, *a, **k)
        except UserError as e:
            self.msg(str(e), "Warning")
        except Cancelled:
            self.msg("Operace zrušena.", "Info")
        except Exception as e:  # noqa: BLE001
            QgsMessageLog.logMessage(traceback.format_exc(), LOG_TAG, _lvl("Critical"))
            self.msg("Neočekávaná chyba: %s (podrobnosti v Log Messages › Implicit Modeller)" % e, "Critical")
    return wrapper


def _spin(lo, hi, val, dec=3, step=1.0):
    s = QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setDecimals(dec)
    s.setSingleStep(step)
    s.setValue(val)
    return s


class ImplicitModellerWindow(QMainWindow):
    """Samostatné nemodální okno nad hlavním oknem QGIS."""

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
        self._task = None
        self._alive = True
        self._persist = {}
        self._build_ui()
        self.on_theme("Light")

    # ================================================================ UI
    def _build_ui(self):
        root = QWidget()
        outer = QVBoxLayout(root)
        outer.setContentsMargins(4, 4, 4, 4)
        split = QSplitter(Qt.Orientation.Horizontal)
        self.left = self._build_left()
        split.addWidget(self.left)
        split.addWidget(self._build_right())
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([290, 820])
        outer.addWidget(split, 1)
        row = QHBoxLayout()
        self.status = QLabel("Připraveno.")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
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
        self.setMinimumSize(900, 560)
        self.resize(1320, 840)

    def showEvent(self, event):
        super().showEvent(event)
        self.visibilityChanged.emit(True)

    def closeEvent(self, event):
        super().closeEvent(event)            # okno se jen skryje, výpočty a data zůstávají
        self.visibilityChanged.emit(False)

    def _reg(self, key, widget):
        self._persist[key] = widget
        return widget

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
        tb = Accordion(exclusive=True)
        tb.addItem(self._page_topography(), "Topography")
        tb.addItem(self._page_drillholes(), "Drillholes")
        tb.addItem(self._page_wireframing(), "Wireframing")
        tb.addItem(self._page_models(), "Geological Models")
        tb.addItem(self._page_blocks(), "Block Models")
        tb.addItem(self._page_charts(), "Charts")
        self.toolbox = tb
        holder = QWidget()
        hl = QVBoxLayout(holder)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.addWidget(tb)
        hl.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setMinimumWidth(270)
        scroll.setWidget(holder)
        return scroll

    def _page_topography(self):
        w = QWidget()
        f = QFormLayout(w)
        self.topo_layer = self._reg("topo.layer", LayerCombo(prefer=("topo", "dem"),
                                                             kinds=("vector", "raster", "pointcloud")))
        self.topo_hint = QLabel("")
        self.topo_hint.setWordWrap(True)
        self.topo_x = self._reg("topo.x", FieldCombo(self.topo_layer, "x", geometry=True))
        self.topo_y = self._reg("topo.y", FieldCombo(self.topo_layer, "y", geometry=True))
        self.topo_z = self._reg("topo.z", FieldCombo(self.topo_layer, "z", geometry=True))
        self.topo_cells = self._reg("topo.cells", QSpinBox())
        self.topo_cells.setRange(10, 300)
        self.topo_cells.setValue(80)
        self.topo_cells.setToolTip("Počet buněk mřížky topografie na delší straně")
        self.topo_maxpts = self._reg("topo.maxpts", QSpinBox())
        self.topo_maxpts.setRange(1000, 2000000)
        self.topo_maxpts.setSingleStep(10000)
        self.topo_maxpts.setValue(150000)
        self.topo_color = self._reg("topo.color", ColorButton((0, 0, 255)))
        f.addRow("Topography", self.topo_layer)
        f.addRow(self.topo_hint)
        f.addRow("X", self.topo_x)
        f.addRow("Y", self.topo_y)
        f.addRow("Z", self.topo_z)
        f.addRow("Grid cells", self.topo_cells)
        f.addRow("Max points", self.topo_maxpts)
        f.addRow("Topo Color", self.topo_color)
        f.addRow(self._btn("Generate Topography", self.on_generate_topo))
        self.btn_section = self._btn("Create Section", self.on_create_section,
                                     "Digitalizace trasy řezu přímo v 3D pohledu")
        f.addRow(self.btn_section)
        self.topo_layer.currentIndexChanged.connect(lambda _=0: self._update_topo_widgets())
        self._update_topo_widgets()
        return w

    def _update_topo_widgets(self):
        """Zapíná jen ty ovládací prvky, které se pro zvolený druh vrstvy použijí."""
        lyr = self.topo_layer.layer()
        is_raster = isinstance(lyr, QgsRasterLayer)
        is_pc = isinstance(lyr, QgsPointCloudLayer)
        is_vec = lyr is not None and not is_raster and not is_pc
        for combo in (self.topo_x, self.topo_y, self.topo_z):
            combo.setEnabled(is_vec)
        self.topo_maxpts.setEnabled(is_pc)
        self.topo_cells.setEnabled(lyr is not None)
        if lyr is None:
            text = "Načtěte DEM (raster), point cloud (LAS/LAZ) nebo tabulku bodů X, Y, Z."
        elif is_raster:
            text = "DEM: výška z pásma 1, převzorkováno na mřížku Grid cells."
        elif is_pc:
            text = "Point cloud: načte se nejvýš Max points bodů (potřebuje hotový index vrstvy)."
        else:
            text = "Tabulka bodů: vyberte pole X, Y, Z (nebo souřadnice z geometrie)."
        self.topo_hint.setText(text)

    def _page_drillholes(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(2, 2, 2, 2)
        inner = Accordion(exclusive=True, sub=True)
        # tabulky
        w = QWidget()
        f = QFormLayout(w)
        self.collar_layer = self._reg("collar.layer", LayerCombo(prefer="collar"))
        self.survey_layer = self._reg("survey.layer", LayerCombo(prefer="survey"))
        self.geo_layer = self._reg("geology.layer", LayerCombo(allow_none=True, prefer="geol"))
        self.assay_layer = self._reg("assay.layer", LayerCombo(allow_none=True, prefer="assay"))
        f.addRow("Collar", self.collar_layer)
        f.addRow("Survey", self.survey_layer)
        f.addRow("Geology", self.geo_layer)
        f.addRow("Assay", self.assay_layer)
        self.chk_dip = self._reg("dip.negdown", QCheckBox("Dip: záporný = dolů (−90° svisle dolů)"))
        self.chk_dip.setChecked(True)
        f.addRow(self.chk_dip)
        hint = QLabel("Tabulky Collar / Survey / Geology / Assay načtěte do QGIS jako vrstvy bez geometrie "
                      "(Add Delimited Text Layer → No geometry, Detect field types). Ukázková data: sample_data/.")
        hint.setWordWrap(True)
        f.addRow(hint)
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
        inner.addItem(w, "Assay Fields")
        lay.addWidget(inner, 1)
        # režim a akce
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
        self.gs_min = self._reg("gs.min", _spin(-1e9, 1e12, 0.5))
        self.gs_max = self._reg("gs.max", _spin(-1e9, 1e12, 2.0))
        self.gs_int = self._reg("gs.interval", _spin(1e-6, 1e12, 0.5))
        f.addRow("Grade", self.gs_grade)
        f.addRow("Min", self.gs_min)
        f.addRow("Max", self.gs_max)
        f.addRow("Interval", self.gs_int)
        f.addRow(self._btn("Generate Grade Shell", self.on_grade_shells,
                           "Experimentální: indikátorová RBF izoplocha pro každý práh"))
        inner.addItem(w, "Grade Shells")
        # lithologies
        w = QWidget()
        f = QFormLayout(w)
        self.lw_lith = QComboBox()
        self.lw_type = QComboBox()
        self.lw_type.addItems(["Deposit", "Vein"])
        f.addRow("Lithology", self.lw_lith)
        f.addRow("Type", self.lw_type)
        f.addRow(self._btn("Model Lithology", self.on_model_lithology,
                           "Samostatné těleso jedné litologie (nejdřív Get Data)"))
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
        inner.addItem(w, "External Wireframe")
        return inner

    def _page_models(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(QLabel("Chronology – přetažením seřaďte:\nnahoře nejmladší → dole nejstarší"))
        self.chrono = QListWidget()
        self.chrono.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.chrono.setMinimumHeight(140)
        lay.addWidget(self.chrono, 1)
        lay.addWidget(self._btn("Build Model", self.on_build_model))
        box = QGroupBox("Model Type")
        f = QFormLayout(box)
        self.res_combo = self._reg("model.resolution", QComboBox())
        self.res_combo.addItems(list(modelling.RESOLUTIONS))
        self.res_combo.setCurrentIndex(1)
        self.smooth_combo = self._reg("model.smoothing", QComboBox())
        for t, v in (("Low (follows data closely)", 1e-4), ("Normal", 1e-3), ("High (smoother)", 1e-2)):
            self.smooth_combo.addItem(t, v)
        self.smooth_combo.setCurrentIndex(1)
        f.addRow("Resolution", self.res_combo)
        f.addRow("Smoothing", self.smooth_combo)
        self.np_check = self._reg("model.numpy", QCheckBox("Use NumPy (faster, more points)"))
        self.np_check.setChecked(accel.numpy_available())
        self.np_check.setEnabled(accel.numpy_available())
        self.np_check.setToolTip("NumPy je součástí QGIS. Při chybě se výpočet automaticky zopakuje v čistém Pythonu."
                                 if accel.numpy_available() else "NumPy není k dispozici – používá se čistý Python.")
        self.np_check.toggled.connect(accel.set_enabled)
        accel.set_enabled(self.np_check.isChecked())
        f.addRow(self.np_check)
        lay.addWidget(box)
        return w

    def _page_blocks(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lab = QLabel("Block Models zatím nejsou implementovány.\n\n"
                     "Autor původního prototypu tuto funkci neukázal ani nespecifikoval; "
                     "záložka je zde jen jako rozšiřitelná kostra.")
        lab.setWordWrap(True)
        lay.addWidget(lab)
        lay.addStretch(1)
        w.setEnabled(False)
        return w

    def _page_charts(self):
        inner = Accordion(exclusive=True, sub=True)
        # basic stats
        w = QWidget()
        f = QFormLayout(w)
        self.bs_layer = self._reg("bs.layer", LayerCombo(prefer="assay"))
        self.bs_field = self._reg("bs.field", FieldCombo(self.bs_layer, "assay", numeric_only=True))
        self.bs_cut = self._reg("bs.cut", _spin(0, 1e12, 10000.0))
        self.bs_mode = self._reg("bs.mode", QComboBox())
        self.bs_mode.addItems(["cap", "exclude"])
        self.bs_mode.setToolTip("cap = hodnoty nad Top Cut se nahradí limitem; exclude = vyřadí se")
        f.addRow("Table", self.bs_layer)
        f.addRow("Field", self.bs_field)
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
        self.h_cut = self._reg("hist.cut", _spin(0, 1e12, 10000.0))
        self.h_min = self._reg("hist.min", _spin(-1e9, 1e12, -1e9))
        self.h_min.setSpecialValueText("none")
        f.addRow("Table", self.h_layer)
        f.addRow("Field", self.h_field)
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
        f.addRow("Table", self.sc_layer)
        f.addRow("Field X", self.sc_x)
        f.addRow("Field Y", self.sc_y)
        f.addRow(self._btn("Plot Scatter", self.on_scatter))
        inner.addItem(w, "Scatter Plot")
        return inner

    # ---------------------------------------------------------------- right
    def _build_right(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        top.addWidget(self._icon_btn("save", self.on_save_config, "Uložit nastavení do JSON"))
        top.addWidget(self._icon_btn("open", self.on_load_config, "Načíst nastavení z JSON"))
        top.addSpacing(12)
        top.addWidget(self._icon_btn("brush", self.on_clear_3d, "Clear 3D – odstraní všechny objekty z 3D pohledu"))
        for name, view, tip in (("view_top", "top", "Pohled shora"), ("view_bottom", "bottom", "Pohled zdola"),
                                ("view_left", "left", "Pohled zleva"), ("view_right", "right", "Pohled zprava"),
                                ("view_iso", "iso", "Izometrický pohled")):
            top.addWidget(self._icon_btn(name, lambda v=view: self.viewer.set_view(v), tip))
        top.addWidget(self._btn("Front", lambda: self.viewer.set_view("front"), "Pohled zepředu"))
        top.addWidget(self._btn("Fit", lambda: self.viewer.fit(), "Přizpůsobit pohled scéně"))
        top.addStretch(1)
        top.addWidget(QLabel("Theme"))
        self.theme_combo = self._reg("ui.theme", QComboBox())
        self.theme_combo.addItems(["Light", "Dark"])
        self.theme_combo.currentTextChanged.connect(self.on_theme)
        top.addWidget(self.theme_combo)
        top.addWidget(QLabel("Background Color"))
        self.bg_button = self._reg("ui.bg", ColorButton((225, 240, 248)))
        self.bg_button.setMinimumWidth(90)
        self.bg_button.colorChanged.connect(self._apply_bg)
        top.addWidget(self.bg_button)
        lay.addLayout(top)

        self.viewer = Viewer3D()
        self.viewer.digitized.connect(self.on_section_digitized)
        self.viewer.digitizingCancelled.connect(self._dig_cancelled)
        self.view2d = SectionView()
        self.chart = ChartCanvas()
        self.table = QTableWidget()
        self.table_title = QLabel("")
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
        self.buffer_spin = self._reg("section.buffer", _spin(0.1, 1e6, 30.0, 1, 5.0))
        self.buffer_spin.valueChanged.connect(lambda _=0: self._refresh_2d())
        r.addWidget(self.buffer_spin)
        r.addWidget(QLabel("Vert. exag."))
        self.vexag_spin = _spin(0.1, 50.0, 1.0, 1, 0.5)
        self.vexag_spin.valueChanged.connect(self._set_vexag)
        r.addWidget(self.vexag_spin)
        r.addStretch(1)
        l2.addLayout(r)
        l2.addWidget(self.view2d, 1)
        self.tabs = QTabWidget()
        self.tabs.addTab(self.viewer, "3D View")
        self.tabs.addTab(w2, "2D View")
        self.tabs.addTab(self.chart, "Charts")
        self.tabs.addTab(tw, "Tables")
        lay.addWidget(self.tabs, 1)

        bottom = QHBoxLayout()
        self.list3d = QListWidget()
        self.list3d.setMaximumHeight(90)
        self.list3d.setToolTip("3D vrstvy – zaškrtnutím zobrazit/skrýt, pravé tlačítko: menu")
        self.list3d.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list3d.customContextMenuRequested.connect(self._menu3d)
        self.list3d.itemChanged.connect(self._item3d_changed)
        self.list2d = QListWidget()
        self.list2d.setMaximumHeight(90)
        self.list2d.setToolTip("2D vrstvy (řezy) – klik zobrazí, pravé tlačítko: export / odstranit")
        self.list2d.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list2d.customContextMenuRequested.connect(self._menu2d)
        self.list2d.currentRowChanged.connect(lambda _=0: self._refresh_2d())
        bottom.addWidget(self.list3d, 1)
        bottom.addWidget(self.list2d, 1)
        form = QFormLayout()
        self.sec_depth = self._reg("section.depth", _spin(0.0, 1e6, 250.0, 2, 10.0))
        self.sec_color = self._reg("section.color", ColorButton((220, 0, 0)))
        form.addRow("Section Depth", self.sec_depth)
        form.addRow("Section Color", self.sec_color)
        self.sec_depth.setToolTip("Svislý rozsah řezu: dno = nejnižší bod topografie podél trasy − Section Depth")
        bottom.addLayout(form, 1)
        lay.addLayout(bottom)
        return w

    # ================================================================ pomocné
    def msg(self, text, level="Info"):
        self.status.setText(text)
        try:
            self.iface.messageBar().pushMessage(LOG_TAG, html.escape(text), level=_lvl(level), duration=8)
        except Exception as exc:  # noqa: BLE001 – message bar nesmí shodit plugin
            QgsMessageLog.logMessage("messageBar selhal: %s" % exc, LOG_TAG, _lvl("Warning"))
        QgsMessageLog.logMessage(text, LOG_TAG, _lvl(level))

    def _run(self, description, func, on_success):
        if self._task is not None:
            raise UserError("Právě běží jiná operace – počkejte, nebo ji zrušte tlačítkem Cancel.")
        task = FuncTask(description, func, lambda r: self._task_ok(on_success, r), self._task_err, self._task_cancelled)
        task.progressChanged.connect(lambda v: self.progress.setValue(int(v)))
        self._task = task
        self.left.setEnabled(False)
        self.progress.setValue(0)
        self.progress.show()
        self.btn_cancel.show()
        self.status.setText(description + " …")
        self._t0 = time.time()
        QgsApplication.taskManager().addTask(task)

    def _task_end(self):
        self._task = None
        self.left.setEnabled(True)
        self.progress.hide()
        self.btn_cancel.hide()

    def shutdown(self):
        """Volá plugin.unload(): zruší běžící úlohu a odpojí signály, aby callbacky nesahaly na zničené widgety."""
        self._alive = False
        task, self._task = self._task, None
        if task is not None:
            with contextlib.suppress(RuntimeError):      # C++ objekt úlohy už nemusí existovat
                task.cancel()
        for combo in self.findChildren(LayerCombo):
            combo.disconnect_project()

    @guard
    def _task_ok(self, cb, result):
        if not self._alive:
            return
        self._task_end()
        cb(result)

    def _task_err(self, exc, tb):
        if not self._alive:
            return
        self._task_end()
        QgsMessageLog.logMessage(tb, LOG_TAG, _lvl("Critical"))
        if isinstance(exc, (ValueError, UserError)):
            self.msg(str(exc), "Warning")
        else:
            self.msg("Výpočet selhal: %s (podrobnosti v Log Messages)" % exc, "Critical")

    def _task_cancelled(self):
        if not self._alive:
            return
        self._task_end()
        self.msg("Operace zrušena.", "Info")

    def _cancel_task(self):
        if self._task is not None:
            self._task.cancel()

    @staticmethod
    def _need(layer, what):
        if layer is None:
            raise UserError("Vyberte vrstvu: %s." % what)
        return layer

    @staticmethod
    def _field(combo, what):
        name = combo.field_name()
        if not name:
            raise UserError("Vyberte pole: %s." % what)
        return name

    def _read(self, layer, names):
        """Řádky [(hodnoty...)] z vrstvy; názvy mohou být <geometry X/Y/Z>."""
        geom_cols = {GEOM_X: 0, GEOM_Y: 1, GEOM_Z: 2}
        fields = layer.fields()
        idxs = [None if n in geom_cols else fields.lookupField(n) for n in names]
        for n, i in zip(names, idxs):
            if i is not None and i < 0:
                raise UserError("Ve vrstvě %s chybí pole %s." % (layer.name(), n))
        out = []
        for feat in layer.getFeatures():
            attrs = feat.attributes()
            geom = None
            row = []
            for n, i in zip(names, idxs):
                if i is not None:
                    row.append(attrs[i])
                    continue
                if geom is None:
                    geom = ()
                    g = feat.geometry()
                    if g is not None and not g.isNull():
                        for pt in g.vertices():      # první vrchol (bod / multibod / ...)
                            geom = (pt.x(), pt.y(), pt.z() if pt.is3D() else float("nan"))
                            break
                row.append(geom[geom_cols[n]] if geom else None)
            out.append(tuple(row))
        return out

    def _read_column(self, layer, field):
        return [v for (raw,) in self._read(layer, [field]) for v in [to_float(raw)] if v is not None]

    # ================================================================ téma
    def on_theme(self, text):
        dark = text == "Dark"
        self.bg_button.blockSignals(True)
        self.bg_button.set_color(DARK_BG if dark else LIGHT_BG)
        self.bg_button.blockSignals(False)
        self.viewer.set_dark(dark)
        self._apply_bg()

    def _apply_bg(self, *_):
        dark = self.theme_combo.currentText() == "Dark"
        c = self.bg_button.color()
        self.viewer.set_background(c)
        self.viewer.set_dark(dark)
        self.view2d.set_theme(dark, c)
        self.chart.set_theme(dark, c)

    def _set_vexag(self, v):
        self.view2d.vexag = v
        self.view2d.scale = None
        self.view2d.update()

    # ================================================================ 3D seznam
    def _refresh_lists(self):
        self.list3d.blockSignals(True)
        self.list3d.clear()
        for o in self.viewer.objects:
            it = QListWidgetItem(o.name)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if o.visible else Qt.CheckState.Unchecked)
            pm = QPixmap(12, 12)
            pm.fill(QColor(*o.color))
            it.setIcon(QIcon(pm))
            it.setData(Qt.ItemDataRole.UserRole, id(o))
            self.list3d.addItem(it)
        self.list3d.blockSignals(False)

    def _obj_of(self, item):
        oid = item.data(Qt.ItemDataRole.UserRole)
        return next((o for o in self.viewer.objects if id(o) == oid), None)

    def _item3d_changed(self, item):
        o = self._obj_of(item)
        if o is not None:
            o.visible = item.checkState() == Qt.CheckState.Checked
            self.viewer._invalidate()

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
            c = QColorDialog.getColor(QColor(*o.color), self, "Barva")
            if c.isValid():
                o.color = (c.red(), c.green(), c.blue())
                self.viewer._invalidate()
        elif a_exp is not None and act == a_exp:
            path, _ = QFileDialog.getSaveFileName(self, "Export OBJ", o.name + ".obj", "Wavefront OBJ (*.obj)")
            if path:
                write_obj(path, o.verts, o.tris, o.name)
                self.msg("Exportováno: " + path, "Success")
        self._refresh_lists()

    def _add_object(self, obj, fit=False):
        self.viewer.add_object(obj, fit=fit)
        self._refresh_lists()

    # ================================================================ topografie
    @guard
    def on_generate_topo(self):
        layer = self._need(self.topo_layer.layer(), "Topography (DEM, point cloud nebo tabulka bodů)")
        cells = self.topo_cells.value()
        self._warn_crs(layer)
        if isinstance(layer, QgsRasterLayer):
            self._topo_done((self._topo_from_raster(layer, cells), 0))
            return
        if isinstance(layer, QgsPointCloudLayer):
            pts, skipped = self._points_from_pointcloud(layer, self.topo_maxpts.value()), 0
        else:
            pts, skipped = self._points_from_table(layer)

        def work(progress, cancelled):
            return Topography.from_points(pts, cells, progress=progress, cancelled=cancelled), skipped

        self._run("Generating topography", work, self._topo_done)

    def _warn_crs(self, layer):
        crs, prj = layer.crs(), QgsProject.instance().crs()
        if crs.isValid() and prj.isValid() and crs != prj:
            self.msg("Vrstva %s má CRS %s, projekt %s. Plugin souřadnice nepřevádí – všechny vstupy musí být "
                     "ve stejném CRS." % (layer.name(), crs.authid(), prj.authid()), "Warning")

    def _points_from_table(self, layer):
        fx, fy, fz = (self._field(self.topo_x, "X"), self._field(self.topo_y, "Y"), self._field(self.topo_z, "Z"))
        rows = self._read(layer, [fx, fy, fz])
        pts = []
        for r in rows:
            v = [to_float(c) for c in r]
            if None not in v:
                pts.append(tuple(v))
        if len(pts) < 3:
            raise UserError("Topografie: nalezeno jen %d platných bodů (X, Y, Z musí být číselná pole). "
                            "Zkontrolujte typy polí (u CSV zapněte „Detect field types“)." % len(pts))
        return pts, len(rows) - len(pts)

    def _topo_from_raster(self, layer, cells):
        ext = layer.extent()
        w, h = ext.width(), ext.height()
        if w <= 0 or h <= 0:
            raise UserError("DEM má prázdný rozsah.")
        if w >= h:
            nx, ny = cells, max(2, int(round(cells * h / w)))
        else:
            nx, ny = max(2, int(round(cells * w / h))), cells
        block = layer.dataProvider().block(1, ext, nx, ny)
        if block is None or not block.isValid():
            raise UserError("Z DEM se nepodařilo přečíst data (pásmo 1).")
        z = [float("nan")] * (nx * ny)
        for r in range(ny):
            base = (ny - 1 - r) * nx                   # řádek 0 rastru je nahoře, v topografii dole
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

    def _points_from_pointcloud(self, layer, max_points):
        """Body z point cloudu přes QgsPointCloudLayerExporter (paměťová vrstva); nejvýš max_points."""
        try:
            from qgis.core import QgsPointCloudLayerExporter     # import až tady: chybějící třída nesmí shodit plugin
            exporter = QgsPointCloudLayerExporter(layer)
            fmt = getattr(QgsPointCloudLayerExporter, "ExportFormat", QgsPointCloudLayerExporter)
            exporter.setFormat(fmt.Memory)
            exporter.setAttributes([])
            exporter.setPointsLimit(int(max_points))
            exporter.prepareExport()
            exporter.doExport()
            vl = exporter.takeExportedLayer()
        except Exception as exc:  # noqa: BLE001 – API point cloudu se mezi verzemi liší; chybu ukážeme uživateli
            QgsMessageLog.logMessage(traceback.format_exc(), LOG_TAG, _lvl("Warning"))
            raise UserError("Point cloud se nepodařilo přečíst (%s). Zkuste ho převést na DEM (Processing) a "
                            "použít raster." % exc) from exc
        if vl is None or vl.featureCount() == 0:
            raise UserError("Z point cloudu nebyly načteny žádné body – počkejte na dokončení indexace vrstvy "
                            "(ikona v pravém dolním rohu QGIS) nebo ho převeďte na DEM.")
        pts = []
        for feat in vl.getFeatures():
            for pt in feat.geometry().vertices():
                if pt.is3D() and math.isfinite(pt.z()):
                    pts.append((pt.x(), pt.y(), pt.z()))
                break
        if len(pts) < 3:
            raise UserError("Point cloud neobsahuje použitelné 3D body.")
        return pts

    def _topo_done(self, res):
        topo, skipped = res
        self.topo = topo
        self.viewer.remove_group("topography")
        v, t = topo.to_mesh()
        self._add_object(SceneObject("Topography", "topography", v, t, color=self.topo_color.rgb(), pickable=True),
                         fit=True)
        extra = " (%d řádků s neplatnými hodnotami vynecháno)" % skipped if skipped else ""
        self.msg("Topografie vytvořena: %d × %d uzlů%s." % (topo.nx, topo.ny, extra), "Success")
        self.tabs.setCurrentIndex(0)

    # ================================================================ řezy
    @guard
    def on_create_section(self):
        if self.viewer.is_digitizing():
            self.viewer.cancel_digitizing()
            return
        if not any(o.pickable for o in self.viewer.objects):
            self.msg("V 3D zatím není žádný povrch pro přichytávání – body se umístí do vodorovné roviny. "
                     "Nejdřív vytvořte topografii.", "Warning")
        self.tabs.setCurrentIndex(0)
        self.btn_section.setText("Cancel digitizing")
        self.viewer.start_digitizing()
        self.viewer.setFocus()
        self.status.setText("Digitalizace řezu: klikejte do 3D pohledu, pravé tlačítko nebo Enter = dokončit.")

    def _dig_cancelled(self):
        self.btn_section.setText("Create Section")
        self.status.setText("Digitalizace řezu ukončena.")

    @guard
    def on_section_digitized(self, pts):
        self.btn_section.setText("Create Section")
        n = len(self.sections) + 1
        sec = build_section("Section %d" % n, pts, self.sec_depth.value(), self.sec_color.rgb(), self.topo)
        v, t = sec.mesh()
        obj = SceneObject(sec.name, "section", v, t, color=sec.color, opacity=0.9)
        self.sections.append((sec, obj))
        self._add_object(obj)
        it = QListWidgetItem(sec.name)
        it.setData(Qt.ItemDataRole.UserRole, sec.name)
        self.list2d.addItem(it)
        self.list2d.setCurrentItem(it)
        self.msg("%s vytvořen (délka %.1f m)." % (sec.name, sec.length), "Success")

    def _drop_section(self, name, remove_3d=True, remove_2d=True):
        """Odstraní řez ze všech míst, kde je evidován (3D scéna, 2D seznam, self.sections)."""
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
        self.view2d.set_section(sec, prof)

    def _menu2d(self, pos):
        item = self.list2d.itemAt(pos)
        if item is None:
            return
        name = item.data(Qt.ItemDataRole.UserRole)
        m = QMenu(self)
        a_png = m.addAction("Export PNG…")
        a_csv = m.addAction("Export profile CSV…")
        a_rm = m.addAction("Remove")
        act = m.exec(self.list2d.mapToGlobal(pos))
        sec = next((s for s, _ in self.sections if s.name == name), None)
        if act is None or sec is None:
            return
        if act == a_rm:
            self._drop_section(name)              # odstraní i 3D objekt řezu
        elif act == a_png:
            self.list2d.setCurrentItem(item)
            self._refresh_2d()
            path, _ = QFileDialog.getSaveFileName(self, "Export PNG", name + ".png", "PNG (*.png)")
            if path:
                self.view2d.grab().save(path)
                self.msg("Exportováno: " + path, "Success")
        elif act == a_csv:
            path, _ = QFileDialog.getSaveFileName(self, "Export CSV", name + ".csv", "CSV (*.csv)")
            if path:
                with open(path, "w", newline="", encoding="utf-8") as fh:
                    fh.write(sec.profile_csv())
                self.msg("Exportováno: " + path, "Success")

    # ================================================================ vrty
    def _read_drill_tables(self):
        collar = self._need(self.collar_layer.layer(), "Collar")
        d = DrillholeData()
        d.load_collars(self._read(collar, [self._field(self.c_id, "Collar HoleID"), self._field(self.c_x, "Collar X"),
                                           self._field(self.c_y, "Collar Y"), self._field(self.c_z, "Collar Z")]))
        if not d.collars:
            raise UserError("Collar: žádný platný řádek. Zkontrolujte mapování polí a jejich číselný typ.")
        survey = self.survey_layer.layer()
        if survey is not None:
            d.load_survey(self._read(survey, [self._field(self.s_id, "Survey HoleID"),
                                              self._field(self.s_depth, "Survey Depth"),
                                              self._field(self.s_dip, "Survey Dip"),
                                              self._field(self.s_az, "Survey Azimuth")]))
        else:
            d.warnings.append("Survey není zvolen – všechny vrty budou svislé.")
        geo = self.geo_layer.layer()
        if geo is not None:
            gfields = [self._field(self.g_id, "Geology HoleID"), self._field(self.g_from, "Geology From"),
                       self._field(self.g_to, "Geology To"), self._field(self.g_lith, "Lithology")]
            d.load_geology(self._read(geo, gfields))
        assay = self.assay_layer.layer()
        if assay is not None:
            afields = [self._field(self.a_id, "Assay HoleID"), self._field(self.a_from, "Assay From"),
                       self._field(self.a_to, "Assay To"), self._field(self.a_val, "Assay")]
            d.load_assays(self._read(assay, afields))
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
        # chronologie: zachovat stávající pořadí, nové litologie přidat dolů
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
        txt = "Get Data: %d vrtů, %d geologických a %d assay intervalů." % (
            len(d.collars), len(d.geology), len(d.assays))
        for w in d.warnings[:6]:
            QgsMessageLog.logMessage(w, LOG_TAG, _lvl("Warning"))
        if d.warnings:
            txt += " Upozornění: " + "; ".join(d.warnings[:3]) + (" …" if len(d.warnings) > 3 else "")
        self.msg(txt, "Warning" if d.warnings else "Success")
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
                raise UserError("Categoric: není načtena žádná geologická tabulka (Geology + pole Lithology) – "
                                "znovu stiskněte Get Data po jejich zvolení.")
            for p0, p1, lith in d.interval_segments(d.geology):
                segs.append((p0, p1, self.lith_colors.get(lith, (150, 150, 150))))
            legend = {"title": "Lithology",
                      "items": [(name, self.lith_colors.get(name, (150, 150, 150))) for name in d.lithologies]}
        elif self.chk_num.isChecked():
            if not d.assays:
                raise UserError("Numeric: není načtena žádná assay tabulka (Assay + pole Assay) – "
                                "znovu stiskněte Get Data po jejím zvolení.")
            vals = sorted(v for *_, v in d.assays)
            lo, hi = percentile(vals, 2), percentile(vals, 98)
            if hi <= lo:                       # 2.–98. percentil splývá → celý rozsah
                lo, hi = vals[0], vals[-1]
            if hi <= lo:                       # všechny hodnoty stejné
                hi = lo + 1.0
            for p0, p1, v in d.interval_segments(d.assays):
                segs.append((p0, p1, ramp_color((v - lo) / (hi - lo))))
            legend = {"title": "%s (2–98 %%)" % (self.a_val.field_name() or "Assay"), "range": (lo, hi)}
        else:
            for tr in d.trajectories.values():
                for a, b in zip(tr.points, tr.points[1:]):
                    segs.append((a, b, (130, 130, 130)))
        self.plot_segs = segs
        self.viewer.remove_group("drillholes")
        self._add_object(SceneObject("Drillholes", "drillholes", segs=segs, seg_width=3.0), fit=not self.viewer.objects)
        self.viewer.legend = legend
        show_names = self.chk_names.isChecked()
        self.viewer.labels = [(tr.collar, h) for h, tr in d.trajectories.items()] if show_names else []
        self.viewer._invalidate()
        self._refresh_2d()
        self.tabs.setCurrentIndex(0)
        self.msg("Vykresleno %d úseků vrtů." % len(segs), "Success")

    @guard
    def on_view_table(self, layer_combo):
        layer = self._need(layer_combo.layer(), "tabulka")
        names = [f.name() for f in layer.fields()]
        self.table.clear()
        self.table.setColumnCount(len(names))
        self.table.setHorizontalHeaderLabels(names)
        limit = max(200, min(5000, 100000 // max(1, len(names))))   # nejvýš ~100 000 buněk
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
        note = ", zobrazeno prvních %d" % limit if layer.featureCount() > limit else ""
        self.table_title.setText("Table: %s (%d řádků%s)" % (layer.name(), len(rows), note))
        self.tabs.setCurrentIndex(3)

    # ================================================================ wireframing
    def _require_drill(self):
        if self.drill is None or not self.drill.trajectories:
            raise UserError("Nejdřív načtěte data vrtů tlačítkem Get Data (Drillholes).")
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
        if group == "lithology":                       # nové těleso nahradí stejnojmenné
            for old in [o for o in self.viewer.objects if o.group == group and o.name in {b[0] for b in bodies}]:
                self.viewer.remove_object(old)
        for i, (name, v, t) in enumerate(bodies):
            col = (colors or {}).get(name) or PALETTE[i % len(PALETTE)]
            self._add_object(SceneObject(name, group, v, t, color=col, opacity=opacity, pickable=True))
        self.viewer.fit()
        for note in accel.pop_notes():
            QgsMessageLog.logMessage(note, LOG_TAG, _lvl("Warning"))
        txt = "Vytvořeno %d těles (%.1f s, %s)." % (len(bodies), time.time() - self._t0, accel.engine_name())
        if warns:
            txt += " " + " ".join(warns[:3])
        self.msg(txt, "Warning" if warns else "Success")
        self.tabs.setCurrentIndex(0)

    @guard
    def on_build_model(self):
        d, topo_fn, ztop = self._model_common()
        order = [self.chrono.item(i).text() for i in range(self.chrono.count())]
        if len(order) < 2:
            raise UserError("Chronology obsahuje méně než dvě litologie – načtěte Geology a stiskněte Get Data.")
        res, smooth = self.res_combo.currentText(), self.smooth_combo.currentData()

        def work(progress, cancelled):
            b = d.bounds()
            diag = math.sqrt((b[1] - b[0]) ** 2 + (b[3] - b[2]) ** 2 + (b[5] - b[4]) ** 2)
            samples = d.sample_geology(max(0.5, diag / 150.0), allowed=set(order))
            return modelling.build_stratigraphic_model(samples, order, b, topo_fn, ztop, res, smooth,
                                                       progress, cancelled)

        self._run("Building geological model", work, lambda r: self._show_bodies(
            "model", r[0], r[1], colors=self.lith_colors))

    @guard
    def on_model_lithology(self):
        d, topo_fn, ztop = self._model_common()
        lith = self.lw_lith.currentText()
        if not lith:
            raise UserError("Žádná litologie – načtěte Geology a stiskněte Get Data.")
        smooth = 1e-4 if self.lw_type.currentText() == "Vein" else 1e-3
        res = self.res_combo.currentText()

        def work(progress, cancelled):
            b = d.bounds()
            diag = math.sqrt((b[1] - b[0]) ** 2 + (b[3] - b[2]) ** 2 + (b[5] - b[4]) ** 2)
            items = [(p, name == lith) for p, name in d.sample_geology(max(0.5, diag / 150.0))]
            return modelling.build_indicator_bodies(items, [(lith, lambda t: 1.0 if t else -1.0)], b, topo_fn, ztop,
                                                    res, smooth, progress, cancelled)

        self._run("Modelling lithology", work, lambda r: self._show_bodies("lithology", r[0], r[1],
                                                                             colors=self.lith_colors))

    @guard
    def on_grade_shells(self):
        d, topo_fn, ztop = self._model_common()
        assay = self._need(self.assay_layer.layer(), "Assay")
        field = self._field(self.gs_grade, "Grade")
        lo, hi, step = self.gs_min.value(), self.gs_max.value(), self.gs_int.value()
        if hi < lo:
            raise UserError("Grade Shells: Max je menší než Min.")
        if not step > 0:
            raise UserError("Grade Shells: Interval musí být kladný.")
        ths = []
        v = lo
        while v <= hi + 1e-12 and len(ths) < 12:
            ths.append(v)
            v += step
        rows = self._read(assay, [self._field(self.a_id, "Assay HoleID"), self._field(self.a_from, "Assay From"),
                                  self._field(self.a_to, "Assay To"), field])
        res = self.res_combo.currentText()
        tmp = DrillholeData()                  # načtení a kontrola dat hned, v hlavním vlákně (je to rychlé)
        tmp.load_assays(rows)
        if not tmp.assays:
            raise UserError("Grade Shells: pole %s nemá žádné platné číselné intervaly. %s"
                            % (field, " ".join(tmp.warnings[:2])))
        for w in tmp.warnings[:3]:
            QgsMessageLog.logMessage(w, LOG_TAG, _lvl("Warning"))
        values = [v for *_, v in tmp.assays]
        if not any(min(values) < t <= max(values) for t in ths):
            raise UserError("Grade Shells: žádný práh (%g … %g) neleží v rozsahu dat %g … %g."
                            % (ths[0], ths[-1], min(values), max(values)))

        def work(progress, cancelled):
            items = d.sample_assays(tmp.assays)
            spec = [("Grade ≥ %g" % t, partial(_label_ge, t)) for t in ths]
            return modelling.build_indicator_bodies(items, spec, d.bounds(), topo_fn, ztop, res, 1e-3,
                                                    progress, cancelled)

        def done(r):
            bodies, warns = r
            cols = {n: ramp_color(i / max(1, len(bodies) - 1)) for i, (n, _, _) in enumerate(bodies)}
            self._show_bodies("gradeshell", bodies, warns, colors=cols, opacity=0.55)

        self._run("Generating grade shells", work, done)

    def on_browse_dxf(self):
        path, _ = QFileDialog.getOpenFileName(self, "Wireframe", "", "DXF (*.dxf);;Všechny soubory (*)")
        if path:
            self.wf_path.setText(path)
            if not self.wf_name.text():
                self.wf_name.setText(os.path.splitext(os.path.basename(path))[0])

    @guard
    def on_import_wireframe(self):
        path = self.wf_path.text().strip()
        if not path or not os.path.isfile(path):
            raise UserError("Soubor wireframu neexistuje: %r" % path)
        name = self.wf_name.text().strip() or os.path.splitext(os.path.basename(path))[0]

        def work(progress, cancelled):
            return dxf_mod.read_dxf(path, progress, cancelled)

        def done(res):
            for w in res.warnings:
                self.msg(w, "Warning")
            idx = sum(1 for o in self.viewer.objects if o.group == "wireframe")
            col = PALETTE[(idx + 3) % len(PALETTE)]
            segs = [(a, b, col) for pl in res.polylines for a, b in zip(pl, pl[1:])]
            if not res.triangles and not segs:
                raise UserError("Soubor neobsahuje žádnou podporovanou geometrii.")
            self._add_object(SceneObject(name, "wireframe", res.vertices, res.triangles, segs=segs, color=col,
                                         seg_width=1.5, pickable=True), fit=True)
            self.msg("Wireframe „%s“ importován: %d trojúhelníků, %d lomených čar. "
                     "Souřadnice se berou tak, jak jsou (bez převodu CRS)."
                     % (name, len(res.triangles), len(res.polylines)), "Success")
            self.tabs.setCurrentIndex(0)

        self._run("Importing wireframe", work, done)

    # ================================================================ grafy
    def _stats_inputs(self, layer_combo, field_combo):
        layer = self._need(layer_combo.layer(), "Table")
        field = self._field(field_combo, "Field")
        vals = self._read_column(layer, field)
        if not vals:
            raise UserError("Pole %s nemá žádné číselné hodnoty." % field)
        return layer, field, vals

    @guard
    def on_show_stats(self):
        layer, field, vals = self._stats_inputs(self.bs_layer, self.bs_field)
        cut = self.bs_cut.value()
        s = stats.describe(vals, cut, self.bs_mode.currentText())
        self.table.clear()
        self.table.setColumnCount(2)
        self.table.setHorizontalHeaderLabels(["index", field])
        self.table.setRowCount(len(s))
        for r, (k, v) in enumerate(s.items()):
            self.table.setItem(r, 0, QTableWidgetItem(k))
            self.table.setItem(r, 1, QTableWidgetItem(repr(v)))
        self.table_title.setText("Basic Stats – %s.%s (Top Cut %g, %s)" % (layer.name(), field, cut,
                                                                           self.bs_mode.currentText()))
        self.tabs.setCurrentIndex(3)

    @guard
    def on_histogram(self):
        layer, field, vals = self._stats_inputs(self.h_layer, self.h_field)
        vmin = None if self.h_min.value() <= self.h_min.minimum() else self.h_min.value()
        edges, counts = stats.histogram(vals, self.h_bins.value(), self.h_cut.value(), vmin)
        title = "Histogram – %s.%s (Top Cut %g)" % (layer.name(), field, self.h_cut.value())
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
            raise UserError("Scatter Plot: méně než dva platné body.")
        self.chart.set_scatter(xs, ys, stats.linear_fit(xs, ys), fx, fy)
        self.tabs.setCurrentIndex(2)

    # ================================================================ ostatní
    @guard
    def on_clear_3d(self):
        if QMessageBox.question(self, "Clear 3D", "Odstranit všechny objekty z 3D pohledu "
                                "(včetně řezů a jejich 2D náhledů)?") != QMessageBox.StandardButton.Yes:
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
               "lith_colors": {k: list(v) for k, v in self.lith_colors.items()}}
        for k, w in self._persist.items():
            if isinstance(w, LayerCombo):
                cfg["widgets"][k] = w.layer_name()
            elif isinstance(w, FieldCombo):
                cfg["widgets"][k] = w.field_name()
            elif isinstance(w, ColorButton):
                cfg["widgets"][k] = w.color().name()
            elif isinstance(w, QComboBox):
                cfg["widgets"][k] = w.currentText()
            elif isinstance(w, QCheckBox):
                cfg["widgets"][k] = w.isChecked()
            elif isinstance(w, (QDoubleSpinBox, QSpinBox)):
                cfg["widgets"][k] = w.value()
        return cfg

    @guard
    def on_save_config(self):
        path, _ = QFileDialog.getSaveFileName(self, "Uložit nastavení", "implicit_modeller.json", "JSON (*.json)")
        if path:
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(self._config_dict(), fh, indent=2, ensure_ascii=False)
            self.msg("Nastavení uloženo: " + path, "Success")

    @guard
    def on_load_config(self):
        path, _ = QFileDialog.getOpenFileName(self, "Načíst nastavení", "", "JSON (*.json)")
        if not path:
            return
        try:
            with open(path, encoding="utf-8") as fh:
                cfg = json.load(fh)
        except (OSError, ValueError) as exc:
            raise UserError("Soubor nastavení nelze načíst: %s" % exc) from exc
        if not isinstance(cfg, dict) or not isinstance(cfg.get("widgets", {}), dict):
            raise UserError("Soubor nenáleží pluginu Implicit Modeller (neočekávaná struktura).")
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
                    i = w.findText(str(v))
                    if i < 0:
                        raise ValueError
                    w.setCurrentIndex(i)
                elif isinstance(w, QCheckBox):
                    w.setChecked(bool(v))
                elif isinstance(w, (QDoubleSpinBox, QSpinBox)):
                    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                        raise ValueError
                    w.setValue(v)
            except (ValueError, TypeError):
                skipped.append(key)

        # nejdřív vrstvy (naplní pole), potom pole, nakonec zbytek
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
        chrono = cfg.get("chronology", [])
        if isinstance(chrono, list):
            self.chrono.clear()
            for name in chrono:
                if isinstance(name, str):
                    self.chrono.addItem(name)
        text = "Nastavení načteno (vrstvy se hledají podle názvu)."
        if skipped:
            text += " Nepodařilo se nastavit: %s." % ", ".join(skipped[:6])
        self.msg(text, "Warning" if skipped else "Success")
