"""Data card (left panel): one place that shows every input in use - topography, the drillhole tables, wireframes /
surfaces and the block model - with its state, source, record counts and warnings, plus quick actions (open the
table, reload, replace the file). Also: opening several files at once with a role assignment, and the check of the
required fields before a calculation starts."""
import html
import os

from qgis.core import QgsMessageLog, QgsProject, QgsRasterLayer, QgsVectorLayer
from qgis.PyQt.QtCore import QTimer
from qgis.PyQt.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout,
                                 QLabel, QMessageBox, QPushButton, QToolButton, QVBoxLayout, QWidget)

from ..core import datacheck
from ..core.i18n import tr, tr_msg
from .block_panel import RESERVED
from .combo_i18n import ctext, fill_combo
from .common import LOG_TAG, UserError, guard, lvl
from .file_loader import find_loaded_layer, format_help, multi_filter, open_file_as_layer
from .retranslate import mark_dynamic
from .widgets import GEOM_X, GEOM_Y, GEOM_Z

COLORS = {"ok": "#2e9d4f", "warn": "#e08a00", "missing": "#d03b3b", "off": "#8a8a8a"}
STATUS_TEXT = {"ok": "Loaded", "warn": "Loaded with warnings", "selected": "Selected - not loaded yet",
               "missing": "Missing", "off": "Not used"}
MAX_WARNINGS_SHOWN = 4


class DataCard(QFrame):
    """One input: title and state on the first line, source / counts, warnings and action buttons."""

    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 4, 6, 4)
        lay.setSpacing(2)
        self.head = mark_dynamic(QLabel(""))
        self.info = mark_dynamic(QLabel(""))
        self.warn = mark_dynamic(QLabel(""))
        for lab in (self.head, self.info, self.warn):
            lab.setWordWrap(True)
        lay.addWidget(self.head)
        lay.addWidget(self.info)
        lay.addWidget(self.warn)
        self.buttons = QHBoxLayout()
        self.buttons.setSpacing(4)
        lay.addLayout(self.buttons)
        self.title = title

    def add_button(self, text, fn, tip=None):
        b = QPushButton(text)
        b.setMaximumHeight(24)
        b.clicked.connect(lambda checked=False, f=fn: f())
        if tip:
            b.setToolTip(tip)
        self.buttons.addWidget(b)
        return b

    def set_state(self, state, info="", warnings=()):
        color = COLORS.get(state if state in COLORS else "warn", COLORS["warn"])
        self.head.setText("<b>%s</b> &nbsp; <span style='color:%s'>&#9679; %s</span>"
                          % (html.escape(tr(self.title)), color, html.escape(tr(STATUS_TEXT[state]))))
        self.info.setText(html.escape(info))
        self.info.setVisible(bool(info))
        shown = list(warnings)[:MAX_WARNINGS_SHOWN]
        extra = len(warnings) - len(shown)
        lines = ["&#9888; " + html.escape(w) for w in shown]
        if extra > 0:
            lines.append(html.escape(tr_msg("... and %d more warnings" % extra)))
        self.warn.setText("<span style='color:%s'>%s</span>" % (COLORS["warn"], "<br>".join(lines)))
        self.warn.setVisible(bool(lines))


class RoleDialog(QDialog):
    """Assign a role (Collar, Survey, ...) to every file picked in the multi-file dialog."""

    def __init__(self, paths, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Assign roles to the files"))
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(tr("Choose what each file contains. Roles are guessed from the file names.")))
        form = QFormLayout()
        self.combos = []
        used = set()
        for path in paths:
            combo = QComboBox()
            fill_combo(combo, ["Ignore"] + list(datacheck.ROLES))
            guess = datacheck.guess_role(path)
            if guess and guess not in used:
                used.add(guess)
                combo.setCurrentIndex(1 + datacheck.ROLES.index(guess))
            self.combos.append((path, combo))
            form.addRow(os.path.basename(path), combo)
        lay.addLayout(form)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay.addWidget(box)

    def assignments(self):
        """[(path, role)] without the ignored files."""
        out = []
        for path, combo in self.combos:
            role = ctext(combo)
            if role in datacheck.ROLES:
                out.append((path, role))
        return out


class DataPanelMixin:
    """The Data card; expects the window's layer / field combos, `drill`, `topo`, `viewer`, `block_model`, `msg`."""

    # ------------------------------------------------------------ build
    def _page_data(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(2, 2, 2, 2)
        row = QHBoxLayout()
        row.addWidget(self._btn("Open Files...", self.on_open_several,
                                "Pick several files at once and assign a role to each (Collar, Survey, Geology, Assay, "
                                "Topography)"))
        row.addWidget(self._btn("Check Inputs", self.on_check_inputs,
                                "Checks the required fields of all selected tables before a calculation"))
        lay.addLayout(row)
        self.crs_reproject = self._reg("crs.reproject", QCheckBox("Reproject inputs to the project CRS"))
        self.crs_reproject.setChecked(True)
        self.crs_reproject.setToolTip("A layer with a coordinate system other than the project's is transformed when it "
                                      "is read (collar X / Y, topography points, DEM, point cloud). X / Y fields of a "
                                      "table are taken to be in the CRS of the layer; tables without a CRS are not "
                                      "changed. Switched off, only a warning is shown.")
        self.crs_reproject.toggled.connect(lambda _=False: self._data_schedule())
        lay.addWidget(self.crs_reproject)
        self.data_cards = {}
        for key, title in (("topo", "Topography"), ("collar", "Collar"), ("survey", "Survey"), ("geology", "Geology"),
                           ("assay", "Assay"), ("mesh", "Wireframes / Surfaces"), ("block", "Block Model")):
            card = DataCard(title)
            self.data_cards[key] = card
            lay.addWidget(card)
        c = self.data_cards
        c["topo"].add_button("Table", self._data_view_topo_table, "Show the attribute table")
        c["topo"].add_button("Reload", self.on_generate_topo, "Generate the topography again from the layer")
        c["topo"].add_button("Replace...", lambda: self.on_load_file(self.topo_layer, "topo"))
        # the layer combos are built by later pages: they are looked up when a button is pressed, not now
        for key, attr in (("collar", "collar_layer"), ("survey", "survey_layer"), ("geology", "geo_layer"),
                          ("assay", "assay_layer")):
            c[key].add_button("Table", lambda a=attr: self.on_view_table(getattr(self, a)), "Show the attribute table")
            c[key].add_button("Reload", self.on_get_data, "Read all drillhole tables again (Get Data)")
            c[key].add_button("Replace...", lambda a=attr: self.on_load_file(getattr(self, a), "table"))
        c["mesh"].add_button("Import...", self._data_import_mesh, "Choose a wireframe file and import it")
        c["block"].add_button("Table", self.on_bm_view_table, "Show the block table")
        self.btn_formats = QToolButton()
        self.btn_formats.setText("Supported formats")
        self.btn_formats.setCheckable(True)
        self.btn_formats.setToolTip("What the plugin can open")
        self.lbl_formats = mark_dynamic(QLabel(""))
        self.lbl_formats.setWordWrap(True)
        self.lbl_formats.setVisible(False)
        self.btn_formats.toggled.connect(self.lbl_formats.setVisible)
        lay.addWidget(self.btn_formats)
        lay.addWidget(self.lbl_formats)
        lay.addStretch(1)
        self._data_timer = QTimer(self)
        self._data_timer.setSingleShot(True)
        self._data_timer.setInterval(120)
        self._data_timer.timeout.connect(self._data_refresh)
        return page

    def _data_connect(self):
        """Refresh the card when a layer or field selection changes (called once all combos exist)."""
        for combo in self._data_role_combos().values():
            combo.currentIndexChanged.connect(lambda _=0: self._data_schedule())
        for _role, slots in self._data_role_slots().items():
            for combo in slots.values():
                combo.currentIndexChanged.connect(lambda _=0: self._data_schedule())
        self._data_refresh()

    def _data_schedule(self):
        if hasattr(self, "_data_timer"):
            self._data_timer.start()

    # ------------------------------------------------------------ role tables
    def _data_role_combos(self):
        return {"topo": self.topo_layer, "collar": self.collar_layer, "survey": self.survey_layer,
                "geology": self.geo_layer, "assay": self.assay_layer}

    def _data_role_slots(self):
        return {
            "Collar": {"HoleID": self.c_id, "X": self.c_x, "Y": self.c_y, "Z": self.c_z},
            "Survey": {"HoleID": self.s_id, "Depth": self.s_depth, "Dip": self.s_dip, "Azimuth": self.s_az},
            "Geology": {"HoleID": self.g_id, "From": self.g_from, "To": self.g_to, "Lithology": self.g_lith},
            "Assay": {"HoleID": self.a_id, "From": self.a_from, "To": self.a_to, "Assay": self.a_val},
            "Topography": {"X": self.topo_x, "Y": self.topo_y, "Z": self.topo_z},
        }

    def _role_combo(self, role):
        return {"Collar": self.collar_layer, "Survey": self.survey_layer, "Geology": self.geo_layer,
                "Assay": self.assay_layer, "Topography": self.topo_layer}[role]

    def _issue_text(self, issue):
        template, args = issue
        return tr_msg(template % tuple(tr(str(a)) for a in args))

    def _mapping_issues(self, role, check_types=True):
        """Required-field problems of one role as translated texts ([] when the layer is fine or not selected)."""
        layer = self._role_combo(role).layer()
        if not isinstance(layer, QgsVectorLayer):
            return []
        numeric = {f.name(): f.isNumeric() for f in layer.fields()}
        if layer.isSpatial():
            numeric.update({GEOM_X: True, GEOM_Y: True, GEOM_Z: True})      # the geometry gives X / Y / Z
        mapping = {slot: combo.field_name() for slot, combo in self._data_role_slots()[role].items()}
        return [self._issue_text(i) for i in datacheck.check_mapping(role, mapping, numeric, check_types)]

    def _crs_differs(self, layer):
        if layer is None:
            return None
        crs, prj = layer.crs(), QgsProject.instance().crs()
        return (crs, prj) if crs.isValid() and prj.isValid() and crs != prj else None

    def _crs_warning(self, layer):
        """A warning text when the CRS differs and the layer is not reprojected, else None."""
        pair = self._crs_differs(layer)
        if pair is None or self.crs_reproject.isChecked():
            return None
        return tr_msg("CRS %s differs from the project CRS %s (coordinates are not transformed)."
                      % (pair[0].authid(), pair[1].authid()))

    def _crs_info(self, layer):
        """A note for the card when the layer is reprojected to the project CRS."""
        pair = self._crs_differs(layer)
        if pair is None or not self.crs_reproject.isChecked():
            return None
        return tr_msg("Reprojected from %s to the project CRS %s." % (pair[0].authid(), pair[1].authid()))

    def _drill_warnings_for(self, role):
        d = self.drill
        if d is None:
            return []
        out = []
        for w in d.warnings:
            mine = w.startswith(role + ":") or (role == "Survey" and (w.startswith("No Survey") or "without survey" in w))
            if mine:
                out.append(tr_msg(w))
        return out

    # ------------------------------------------------------------ refresh
    def _data_refresh(self):
        if not hasattr(self, "data_cards"):
            return
        self.lbl_formats.setText(format_help("all"))
        self._refresh_topography_card()
        for role, key in (("Collar", "collar"), ("Survey", "survey"), ("Geology", "geology"), ("Assay", "assay")):
            self._refresh_table_card(role, key)
        self._refresh_mesh_card()
        self._refresh_block_card()

    def _refresh_topography_card(self):
        card = self.data_cards["topo"]
        layer = self.topo_layer.layer()
        warnings = []
        if layer is None:
            card.set_state("missing", tr("No topography source selected."))
            return
        kind = tr("DEM raster") if isinstance(layer, QgsRasterLayer) else \
            tr("point table") if isinstance(layer, QgsVectorLayer) else tr("point cloud")
        info = "%s - %s" % (layer.name(), kind)
        if isinstance(layer, QgsVectorLayer):
            info += tr_msg(" (%d points)" % layer.featureCount())
            warnings += self._mapping_issues("Topography")
            if layer.featureCount() == 0:
                warnings.append(tr("The layer has no records."))
        crs = self._crs_warning(layer)
        if crs:
            warnings.append(crs)
        note = self._crs_info(layer)
        if note:
            info += "\n" + note
        if self.topo is not None:
            info += "\n" + tr_msg("Surface: %d x %d nodes" % (self.topo.nx, self.topo.ny))
            card.set_state("warn" if warnings else "ok", info, warnings)
        else:
            card.set_state("selected", info, warnings)

    def _refresh_table_card(self, role, key):
        card = self.data_cards[key]
        combo = self._role_combo(role)
        layer = combo.layer()
        optional = role in ("Geology", "Assay")
        if layer is None:
            card.set_state("off" if optional else "missing",
                           tr("Optional table - not selected.") if optional else tr("No table selected."))
            return
        warnings = []
        info = layer.name()
        if isinstance(layer, QgsVectorLayer):
            info += tr_msg(" (%d rows)" % layer.featureCount())
            if layer.featureCount() == 0:
                warnings.append(tr("The layer has no records."))
        warnings += self._mapping_issues(role)
        spatial = isinstance(layer, QgsVectorLayer) and layer.isSpatial()
        crs = self._crs_warning(layer) if spatial else None
        if crs:
            warnings.append(crs)
        note = self._crs_info(layer) if spatial else None
        if note:
            info += "\n" + note
        d = self.drill
        loaded = None
        if d is not None:
            warnings += self._drill_warnings_for(role)
            counts = {"Collar": tr_msg("%d holes loaded" % len(d.collars)),
                      "Survey": tr_msg("%d holes with a survey loaded" % len(d.surveys)),
                      "Geology": tr_msg("%d intervals, %d lithologies loaded" % (len(d.geology), len(d.lithologies))),
                      "Assay": self._assay_summary_text(d)}
            loaded = counts[role]
            info += "\n" + loaded
        card.set_state(("warn" if warnings else "ok") if loaded else "selected", info, warnings)

    def _refresh_mesh_card(self):
        card = self.data_cards["mesh"]
        objs = [o for o in self.viewer.objects if o.group in ("wireframe", "gradeshell", "lithology", "model")
                and o.tris]
        if not objs:
            card.set_state("off", tr("No wireframe or surface in the 3D scene."))
            return
        warnings = []
        for o in objs:
            rep = self._quick_mesh_report(o)
            if rep is not None:
                warnings += self._problem_texts(o.name, rep)
        names = ", ".join(o.name for o in objs[:6]) + (" ..." if len(objs) > 6 else "")
        card.set_state("warn" if warnings else "ok", tr_msg("%d meshes in the 3D scene: %s" % (len(objs), names)),
                       warnings)

    def _refresh_block_card(self):
        card = self.data_cards["block"]
        m = self.block_model
        if m is None:
            card.set_state("missing", tr("No block model created yet."))
            return
        g = m.grid
        info = tr_msg("%d x %d x %d = %s blocks, %s active" % (g.nx, g.ny, g.nz, format(g.total_blocks, ","),
                                                               format(m.active_count(), ",")))
        grades = [k for k in m.numeric_attributes() if k not in RESERVED and not k.endswith(("_n", "_kv", "_fraction"))]
        if grades:
            info += "\n" + tr_msg("Grade attributes: %s" % ", ".join(grades[:8]))
        warnings = []
        if not grades:
            warnings.append(tr("No grade has been estimated yet."))
        if not any(m.attributes.get("lithology", ())) and not any(m.attributes.get("domain", ())):
            warnings.append(tr("No lithology / domain has been assigned."))
        card.set_state("warn" if warnings else "ok", info, warnings)

    @guard
    def _data_view_topo_table(self):
        if not isinstance(self.topo_layer.layer(), QgsVectorLayer):
            raise UserError("The topography source is a raster or a point cloud - it has no attribute table.")
        self.on_view_table(self.topo_layer)

    def _data_import_mesh(self):
        self.on_browse_dxf()
        if self.wf_path.text().strip():
            self.on_import_wireframe()

    # ------------------------------------------------------------ checks
    def _read_tipped(self, layer, names, numeric_flags, xy=None):
        """`_read`, plus a tip in the message bar when a numeric column holds text such as '1,5' or '1 200'."""
        rows = self._read(layer, names, xy)
        tips = []
        for i, (name, must_be_numeric) in enumerate(zip(names, numeric_flags, strict=False)):
            if not must_be_numeric or name in (GEOM_X, GEOM_Y, GEOM_Z):
                continue
            diag = datacheck.diagnose_numeric_text([r[i] for r in rows])
            if diag:
                template, args = datacheck.numeric_tip(name, diag)
                tips.append(template % args)
        for text in tips[1:]:
            QgsMessageLog.logMessage(tr_msg(text), LOG_TAG, lvl("Warning"))
        if tips:
            self.msg(tips[0], "Warning")
        return rows

    def _blocking_issues(self, roles):
        """Texts of the problems that make a calculation impossible (a required field is not selected)."""
        out = []
        for role in roles:
            if self._role_combo(role).layer() is None:
                if role == "Collar":
                    out.append(tr("Collar: no table selected."))
                continue
            out += self._mapping_issues(role, check_types=False)
        return out

    def _require_inputs(self, roles=("Collar", "Survey", "Geology", "Assay")):
        """Raises one UserError that lists every missing required field (instead of stopping at the first)."""
        issues = self._blocking_issues(roles)
        if issues:
            raise UserError(tr("Fix the inputs first:") + " " + " ".join(issues))

    @guard
    def on_check_inputs(self):
        problems = []
        roles = ("Collar", "Survey", "Geology", "Assay", "Topography")
        if all(self._role_combo(role).layer() is None for role in roles):
            raise UserError("No input data were imported: load data first (the Data card), or use the layers of the "
                            "project.")
        for role in roles:
            if self._role_combo(role).layer() is not None:
                problems += self._mapping_issues(role)
        if problems:
            QMessageBox.warning(self, tr("Check Inputs"), "\n".join(problems))
            self.msg("Check Inputs: %d problems found." % len(problems), "Warning")
        else:
            self.msg("Check Inputs: all selected tables have the required fields.", "Success")
        self._data_refresh()

    @guard
    def on_open_several(self):
        paths, _ = QFileDialog.getOpenFileNames(self, tr("Open data files"), self._start_dir(),
                                                multi_filter())
        if not paths:
            return
        self._remember_dir(paths[0])
        dlg = RoleDialog(paths, self)
        if not dlg.exec():
            return
        loaded = []
        seen = set()
        for path, role in dlg.assignments():
            if role in seen:
                self.msg("Role %s was assigned to more than one file - only the first is used." % tr(role), "Warning")
                continue
            was_open = find_loaded_layer(path) is not None
            layer = open_file_as_layer(path, "topo" if role == "Topography" else "table", self)
            if layer is None:
                continue
            if not self._role_combo(role).select_layer(layer):
                self.msg("%s cannot be used as %s (wrong layer type)." % (os.path.basename(path), tr(role)), "Warning",
                         dialog=True)
                if not was_open:                         # do not leave a layer in the project that nothing uses
                    QgsProject.instance().removeMapLayer(layer.id())
                continue
            seen.add(role)                               # a role is used up only by a file that really got it
            loaded.append(role)
        if not loaded:
            return
        problems = []
        for role in loaded:
            if role != "Topography":
                problems += self._mapping_issues(role)
        self._data_refresh()
        if problems:
            QMessageBox.warning(self, tr("Check Inputs"), "\n".join(problems))
        self.msg("Opened %d files (%s)." % (len(loaded), ", ".join(tr(r) for r in loaded)),
                 "Warning" if problems else "Success")
