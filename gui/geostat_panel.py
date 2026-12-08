"""Geostatistics sections (mixed into the main window): compositing of assay intervals, variogram, distribution
charts (box plot, cumulative curve, grade-tonnage curve), comparison of grade attributes and clipping of model
meshes by another mesh or surface."""
import math

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QGroupBox, QLabel, QLineEdit, QListWidgetItem,
                                 QSpinBox, QWidget)

from ..core import block_model as bm
from ..core import meshquery, modelling, stats
from ..core.compositing import composite_intervals
from ..core.drillholes import DrillholeData
from ..core.i18n import tr, tr_msg
from ..core.variogram import experimental_variogram, suggest_model
from .combo_i18n import Raw, ctext, fill_combo, find_value
from .common import UserError, guard, make_spin
from .viewer3d import SceneObject
from .widgets import FieldCombo, LayerCombo

CHART_TYPES = ("Box plot", "Cumulative curve", "Grade-tonnage curve")
MAX_BOXES = 12
CLIP_TARGET_GROUPS = ("model", "gradeshell", "lithology", "wireframe")


class GeostatMixin:
    """Expects the window's shared helpers (_reg, _btn, _run, _layer_row, msg, tabs, chart, table, viewer, drill)."""

    # ================================================================ compositing
    def _page_compositing(self):
        w = QWidget()
        f = QFormLayout(w)
        self.cp_len = self._reg("comp.length", make_spin(0.01, 10000.0, 2.0, 2, 0.5))
        self.cp_gap = self._reg("comp.gap", QComboBox())
        fill_combo(self.cp_gap, [("Ignore gaps (mean of the sampled part)", "skip"), ("Gaps count as zero", "zero")])
        self.cp_rem = self._reg("comp.remainder", QComboBox())
        fill_combo(self.cp_rem, [("Merge the short end piece into the previous composite", "merge"),
                                 ("Keep the short end piece", "keep"), ("Drop the short end piece", "drop")])
        self.cp_minfrac = self._reg("comp.minfrac", make_spin(0.0, 1.0, 0.5, 2, 0.1))
        self.cp_minfrac.setToolTip("An end piece shorter than this fraction of the composite length is treated "
                                   "by the rule above")
        self.cp_mincov = self._reg("comp.mincov", make_spin(0.0, 1.0, 0.0, 2, 0.1))
        self.cp_mincov.setToolTip("Composites with less than this fraction of their length covered by samples are dropped")
        f.addRow("Composite length (m)", self.cp_len)
        f.addRow("Missing intervals", self.cp_gap)
        f.addRow("Hole end", self.cp_rem)
        f.addRow("Short piece below (fraction)", self.cp_minfrac)
        f.addRow("Minimum coverage", self.cp_mincov)
        f.addRow(QLabel("Composites are length-weighted means of the Assay Fields selection. Tick 'Use composites' in "
                        "Grade Estimation or Variogram to use them there; the top cut is applied to the composites."))
        f.addRow(self._btn("Composite Assays", self.on_composite, "Shows the composites in the Tables tab"))
        return w

    def _composite_params(self):
        return {"length": self.cp_len.value(), "gap_mode": self.cp_gap.currentData(),
                "remainder": self.cp_rem.currentData(), "min_fraction": self.cp_minfrac.value(),
                "min_coverage": self.cp_mincov.value()}

    @guard
    def on_composite(self):
        layer = self._need(self.assay_layer.layer(), "Assay")
        rows = self._read_tipped(layer, [self._field(self.a_id, "Assay HoleID"), self._field(self.a_from, "Assay From"),
                                         self._field(self.a_to, "Assay To"), self._field(self.a_val, "Assay")],
                                 (False, True, True, True))
        tmp = DrillholeData()
        tmp.load_assays(rows)
        if not tmp.assays:
            raise UserError("Compositing: the assay field has no valid numeric intervals.")
        params = self._composite_params()
        try:
            comp, info = composite_intervals(tmp.assays, **params)
        except ValueError as exc:
            raise UserError(str(exc)) from exc
        if not comp:
            raise UserError("Compositing produced no composites - lower the minimum coverage.")

        def wmean(items):
            length = sum(t - f for _, f, t, _ in items)
            return sum((t - f) * v for _, f, t, v in items) / length if length > 0 else 0.0

        self._bm_show_table([tr("HoleID"), tr("From"), tr("To"), tr("Composite grade")], comp,
                            tr_msg("Composites of %g m - %s" % (params["length"], self._field(self.a_val, "Assay"))))
        self.msg("Compositing: %d intervals -> %d composites in %d holes (%d dropped). Length-weighted mean %.4g -> %.4g."
                 % (info["in"], info["out"], info["holes"], info["dropped"], wmean(tmp.assays), wmean(comp)), "Success")

    # ================================================================ charts: distribution and variogram
    def _chart_extra_pages(self, inner):
        # distribution
        w = QWidget()
        f = QFormLayout(w)
        self.d_type = self._reg("dist.type", QComboBox())
        fill_combo(self.d_type, list(CHART_TYPES))
        self.d_source = self._reg("dist.source", QComboBox())
        fill_combo(self.d_source, ["QGIS table", "Block model"])
        self.d_layer = self._reg("dist.layer", LayerCombo(prefer="assay"))
        self.d_field = self._reg("dist.field", FieldCombo(self.d_layer, "assay", numeric_only=True))
        self.dist_battr = QComboBox()
        self.d_cut = self._reg("dist.cut", make_spin(0, 1e12, 10000.0))
        self.d_mode = self._reg("dist.mode", QComboBox())
        fill_combo(self.d_mode, ["cap", "exclude"])
        self.d_group = self._reg("dist.group", QComboBox())
        fill_combo(self.d_group, ["None", "Lithology", "Domain"])
        self.d_group.setToolTip("Block model only: one box / curve per lithology or domain")
        self.d_cutoffs = self._reg("dist.cutoffs", QLineEdit("0.5, 1"))
        self.d_cutoffs.setToolTip("Cut-offs drawn as vertical lines (cumulative and grade-tonnage curves)")
        f.addRow("Chart", self.d_type)
        f.addRow("Source", self.d_source)
        f.addRow("Table", self._layer_row(self.d_layer))
        f.addRow("Field", self.d_field)
        f.addRow("Block attribute", self.dist_battr)
        f.addRow("Top Cut", self.d_cut)
        f.addRow("Top Cut mode", self.d_mode)
        f.addRow("Group By", self.d_group)
        f.addRow("Cut-offs", self.d_cutoffs)
        f.addRow(self._btn("Plot Chart", self.on_distribution))
        inner.addItem(w, "Distribution")
        # variogram
        w = QWidget()
        f = QFormLayout(w)
        self.vg_lag = self._reg("vario.lag", make_spin(0.001, 1e9, 10.0, 2, 5.0))
        self.vg_n = self._reg("vario.nlags", QSpinBox())
        self.vg_n.setRange(2, 100)
        self.vg_n.setValue(12)
        self.vg_comp = self._reg("vario.usecomp", QCheckBox("Use composites (Drillholes > Compositing)"))
        self.vg_model = self._reg("vario.model", QCheckBox("Show the model (Grade Estimation > Variogram)"))
        self.vg_model.setChecked(True)
        f.addRow(QLabel("Omnidirectional semivariogram of the loaded Assay field (run Get Data first). "
                        "The top cut of Grade Estimation is applied."))
        f.addRow("Lag (m)", self.vg_lag)
        f.addRow("Number of lags", self.vg_n)
        f.addRow(self.vg_comp)
        f.addRow(self.vg_model)
        f.addRow(self._btn("Plot Variogram", self.on_variogram))
        inner.addItem(w, "Variogram")

    # ------------------------------------------------------------ distribution
    @guard
    def on_distribution(self):
        kind = ctext(self.d_type)
        cut, mode = self.d_cut.value(), ctext(self.d_mode)
        group_name = ctext(self.d_group)
        group = {"None": None, "Lithology": "lithology", "Domain": "domain"}[group_name]
        cutoff_list = bm.parse_cutoffs(self.d_cutoffs.text()) if kind != "Box plot" else None
        from_blocks = ctext(self.d_source) == "Block model"
        if kind == "Grade-tonnage curve":
            self._plot_grade_tonnage(group, cutoff_list)
            return
        if group and not from_blocks:
            self.msg("Group By works with the block model source - the table is plotted as one group.", "Warning")
            group = None
        sets = []                      # [(label, values)]
        if from_blocks:
            field = ctext(self.dist_battr)
            if not field:
                raise UserError("Choose a block attribute (create and estimate the block model first).")
            m = self._bm_require_model()
            col = m.attributes[field]
            if group:
                gcol = m.attributes[group]
                if not any(gcol):
                    raise UserError("The %s attribute is empty - run Assign Geology first." % group)
                buckets = {}
                for i in range(m.grid.total_blocks):
                    if m.attributes["active"][i] and col[i] is not None:
                        buckets.setdefault(gcol[i] or "(none)", []).append(col[i])
                sets = sorted(buckets.items())
            else:
                sets = [(tr("All"), self._bm_column_values(field))]
            title_src = "Block Model"
        else:
            layer = self._need(self.d_layer.layer(), "Table")
            field = self._field(self.d_field, "Field")
            sets = [(layer.name(), self._read_column(layer, field))]
            title_src = layer.name()
        sets = [(n, v) for n, v in sets if v][:MAX_BOXES]
        if not sets:
            raise UserError("Field %s has no numeric values." % field)
        title = tr_msg("%s - %s.%s (Top Cut %g)" % (tr(kind), tr(title_src), field, cut))
        if kind == "Box plot":
            boxes = [(name, stats.boxplot_stats(vals, cut, mode)) for name, vals in sets]
            self.chart.set_boxes(boxes, field, title)
        else:
            series = [{"points": stats.cumulative_curve(vals, cut, mode), "label": name, "style": "line"}
                      for name, vals in sets]
            self.chart.set_lines(series, field, tr("cumulative %"), title, [(c, "%g" % c) for c in cutoff_list or []])
        self.tabs.setCurrentIndex(2)

    def _plot_grade_tonnage(self, group, cutoff_list):
        m = self._bm_require_model()
        field = ctext(self.dist_battr)
        if not field:
            raise UserError("Choose a block attribute (create and estimate the block model first).")
        bm.update_tonnage(m, self.bm_density.value())
        names = [None]
        if group:
            if not any(m.attributes[group]):
                raise UserError("The %s attribute is empty - run Assign Geology first." % group)
            names = sorted({m.attributes[group][i] or "(none)" for i in range(m.grid.total_blocks)
                            if m.attributes["active"][i]})[:6]
        series = []
        try:
            for name in names:
                curve = bm.grade_tonnage_curve(m, field, 40, group if name else None, name)
                total = curve[0][1]
                tag = (" - " + name) if name else ""
                series.append({"points": [(c, 100.0 * t / total) for c, t, _g, _m in curve if total > 0],
                               "label": tr("Tonnage above cut-off (%)") + tag, "style": "line", "axis": 1})
                series.append({"points": [(c, g) for c, _t, g, _m in curve if g is not None],
                               "label": tr("Mean grade") + tag, "style": "line", "axis": 2})
        except ValueError as exc:
            raise UserError(str(exc)) from exc
        self.chart.set_lines(series, tr("Cut-off"), tr("Tonnage (% of total)"),
                             tr_msg("Grade-tonnage curve - %s" % field), [(c, "%g" % c) for c in cutoff_list or []],
                             tr("Mean grade"))
        self.tabs.setCurrentIndex(2)

    # ------------------------------------------------------------ variogram
    def _vario_samples(self, use_composites):
        """([(x, y, z)], [value]) of the loaded assays, with composites and top cut when requested."""
        d = self._require_drill()
        if not d.assays:
            raise UserError("No assay intervals are loaded - select the Assay table and press Get Data.")
        items = d.assays
        if use_composites:
            try:
                items, _info = composite_intervals(items, **self._composite_params())
            except ValueError as exc:
                raise UserError(str(exc)) from exc
        cut, mode = self.bm_cut.value(), ctext(self.bm_cut_mode)
        pts, vals = [], []
        for hid, f_, t_, v in items:
            traj = d.trajectories.get(hid)
            if traj is None or (mode == "exclude" and v > cut):
                continue
            pts.append(traj.position_at((f_ + t_) / 2.0))
            vals.append(min(v, cut) if mode == "cap" else v)
        if len(vals) < 3:
            raise UserError("The variogram needs at least 3 samples with a trajectory.")
        return pts, vals

    @guard
    def on_variogram(self):
        pts, vals = self._vario_samples(self.vg_comp.isChecked())
        lag, nlags = self.vg_lag.value(), self.vg_n.value()
        model = self._bm_variogram() if self.vg_model.isChecked() else None
        field = self.a_val.field_name() or "Assay"

        def work(progress, cancelled):
            return experimental_variogram(pts, vals, lag, nlags, cancelled=cancelled)

        def done(exp):
            if not exp:
                raise UserError("No sample pairs fall into the lags - increase the lag distance.")
            var = stats.describe(vals)["std"] ** 2
            hmax = max(h for h, _g, _n in exp)
            series = [{"points": [(h, g) for h, g, _n in exp], "label": tr("Experimental"), "style": "dots"},
                      {"points": [(0.0, var), (hmax * 1.05, var)], "label": tr("Variance"), "style": "line"}]
            if model is not None:
                xs = [hmax * 1.05 * k / 60.0 for k in range(61)]
                series.append({"points": [(x, model.gamma(x)) for x in xs], "label": tr("Model"), "style": "line"})
            pairs = sum(n for _h, _g, n in exp)
            self.chart.set_lines(series, tr("Distance (m)"), tr("Semivariance"),
                                 tr_msg("Variogram - %s (%d samples, %d pairs)" % (field, len(vals), pairs)))
            self.tabs.setCurrentIndex(2)

        self._run("Computing variogram", work, done)

    @guard
    def on_vario_suggest(self):
        pts, vals = self._vario_samples(self.bm_use_comp.isChecked())
        d = self.drill
        b = d.bounds()
        diag = math.sqrt((b[1] - b[0]) ** 2 + (b[3] - b[2]) ** 2 + (b[5] - b[4]) ** 2) if b else 100.0
        lag, nlags = max(0.1, diag / 30.0), 12
        kind = ctext(self.bm_vg_kind)

        def work(progress, cancelled):
            return experimental_variogram(pts, vals, lag, nlags, cancelled=cancelled)

        def done(exp):
            if not exp:
                raise UserError("No sample pairs fall into the lags - the data are too sparse for a variogram.")
            try:
                model = suggest_model(exp, stats.describe(vals)["std"] ** 2, kind)
            except ValueError as exc:
                raise UserError(str(exc)) from exc
            self.bm_vg_nug.setValue(model.nugget)
            self.bm_vg_sill.setValue(model.sill)
            self.bm_vg_range.setValue(model.range)
            self.msg("Variogram suggested: nugget %.4g, sill %.4g, range %.4g m. Check it in Charts > Variogram."
                     % (model.nugget, model.sill, model.range), "Success")

        self._run("Computing variogram", work, done)

    # ================================================================ block comparison
    def _bm_fill_compare(self, names):
        keep = {self.bm_cmp_list.item(i).text() for i in range(self.bm_cmp_list.count())
                if self.bm_cmp_list.item(i).checkState() == Qt.CheckState.Checked}
        self.bm_cmp_list.clear()
        for name in names:
            it = QListWidgetItem(name)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if name in keep else Qt.CheckState.Unchecked)
            self.bm_cmp_list.addItem(it)

    @guard
    def on_bm_compare(self):
        m = self._bm_require_model()
        fields = [self.bm_cmp_list.item(i).text() for i in range(self.bm_cmp_list.count())
                  if self.bm_cmp_list.item(i).checkState() == Qt.CheckState.Checked]
        if not fields:
            raise UserError("Tick the grade attributes to compare (different elements or estimation methods).")
        bm.update_tonnage(m, self.bm_density.value())
        group = {"None": None, "Lithology": "lithology", "Domain": "domain"}[ctext(self.bm_sum_group)]
        if group and not any(m.attributes[group]):
            raise UserError("The %s attribute is empty - run Assign Geology first." % group)
        try:
            cutoffs = bm.parse_cutoffs(self.bm_cutoffs.text())
            rows = bm.compare_grades(m, fields, group, cutoffs)
        except ValueError as exc:
            raise UserError(str(exc)) from exc
        self._bm_show_table([tr(h) for h in bm.COMPARE_COLUMNS], rows,
                            tr_msg("Comparison of %d grade attributes" % len(fields)))

    # ================================================================ clipping of model meshes
    def _page_clip_models(self):
        box = QGroupBox("Clip Model Objects")
        f = QFormLayout(box)
        self.clip_target = QComboBox()
        self.clip_by = QComboBox()
        self.clip_mode = self._reg("clip.mode", QComboBox())
        fill_combo(self.clip_mode, ["Keep inside mesh", "Remove inside mesh", "Keep below surface", "Keep above surface"])
        f.addRow("Object", self.clip_target)
        f.addRow("Clip by", self.clip_by)
        f.addRow("Mode", self.clip_mode)
        f.addRow(self._btn("Clip Model", self.on_clip_model,
                           "Creates a clipped copy of the object (a vein, lens or model unit) limited by a closed mesh "
                           "or by one side of a surface; triangles are kept or dropped by their centre"))
        return box

    def _clip_refresh(self):
        objs = [o for o in self.viewer.objects if o.tris]
        for combo, wanted in ((self.clip_target, [o.name for o in objs if o.group in CLIP_TARGET_GROUPS]),
                              (self.clip_by, [o.name for o in objs])):
            keep = ctext(combo)
            combo.blockSignals(True)
            fill_combo(combo, [Raw(n) for n in wanted])
            i = find_value(combo, keep)
            combo.setCurrentIndex(i if i >= 0 else 0)
            combo.blockSignals(False)

    @guard
    def on_clip_model(self):
        target = next((o for o in self.viewer.objects if o.name == ctext(self.clip_target) and o.tris), None)
        cutter = next((o for o in self.viewer.objects if o.name == ctext(self.clip_by) and o.tris), None)
        if target is None or cutter is None:
            raise UserError("Choose the object to clip and the mesh or surface to clip it by.")
        if target is cutter:
            raise UserError("An object cannot be clipped by itself.")
        mode = ctext(self.clip_mode)
        surface = "surface" in mode
        auto = self.bm_autorepair.isChecked()
        tv, tt, cv, ct = target.verts, target.tris, cutter.verts, cutter.tris
        cents = [tuple(sum(tv[i][k] for i in tri) / 3.0 for k in range(3)) for tri in tt]
        name, color = "%s (clipped)" % target.name, target.color

        def work(progress, cancelled):
            report = info = None
            if surface:
                heights = meshquery.surface_heights(cents, cv, ct, progress=progress, cancelled=cancelled)
                if mode == "Keep below surface":
                    flags = [h is not None and c[2] <= h for c, h in zip(cents, heights)]
                else:
                    flags = [h is not None and c[2] >= h for c, h in zip(cents, heights)]
            else:
                v, t, report, info = modelling.prepare_for_inside(cv, ct, auto)
                inside = meshquery.points_in_mesh(cents, v, t, progress=progress, cancelled=cancelled)
                flags = inside if mode == "Keep inside mesh" else [not x for x in inside]
            return modelling.clip_mesh(tv, tt, flags) + (report, info)

        def done(res):
            verts, tris, report, info = res
            if report is not None:
                self._mesh_check_messages(cutter.name, report, info)
            if not tris:
                raise UserError("Nothing is left after clipping - check the mode and that the meshes overlap.")
            self._add_object(SceneObject(name, "wireframe", verts, tris, color=color, pickable=True), fit=False)
            self.msg("Clipped \"%s\": %d of %d triangles kept." % (name, len(tris), len(tt)), "Success")
            self.tabs.setCurrentIndex(0)

        self._run("Clipping the model", work, done)
