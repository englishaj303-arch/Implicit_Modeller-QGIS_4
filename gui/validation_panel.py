"""Model check (mixed into the main window): cross-validation of the implicit geological model and of the grade
estimates, and reports that compare the logged drillhole intervals with the predictions."""
import math

from qgis.core import QgsMessageLog
from qgis.PyQt.QtWidgets import QComboBox, QFileDialog, QFormLayout, QGroupBox, QLabel, QSpinBox, QVBoxLayout, QWidget

from ..core import accel, block_model as bm, contacts, modelling, stats, validation
from ..core.i18n import tr, tr_msg
from .combo_i18n import ctext, fill_combo
from .common import LOG_TAG, UserError, file_errors, guard, lvl
from .retranslate import mark_dynamic
from .viewer3d import SceneObject

GEO_SCHEMES = (("Leave one drillhole out", validation.HOLE), ("K-fold (drillholes)", validation.KFOLD),
               ("Fit to all data (no hold-out)", validation.FIT))
GRADE_SCHEMES = GEO_SCHEMES[:2] + (("Leave one sample out", validation.SAMPLE),) + GEO_SCHEMES[2:]
GEO_VIEWS = ("Summary", "Intervals", "Contacts", "Confusion")
GRADE_VIEWS = ("Summary", "By unit", "Samples")
GROUP, MISMATCH_COLOR = "validation", (230, 20, 20)
STATISTICS = (("n", "Samples estimated"), ("missing", "Not estimated"), ("mean_actual", "Mean measured"),
              ("mean_predicted", "Mean predicted"), ("bias", "Bias (predicted - measured)"),
              ("mae", "Mean absolute error"), ("rmse", "Root mean square error"), ("r", "Correlation r"),
              ("slope", "Slope (measured on predicted)"), ("std_mean", "Standardised error: mean (ideal 0)"),
              ("std_var", "Standardised error: variance (ideal 1)"))


class ValidationMixin:
    """Expects `drill`, `viewer`, `chart`, `_require_drill`, `_run`, `_btn`, `_reg`, `_order`, `_contact_model`,
    `_model_faults`, `_structures`, `_interp_controls`, `_bm_estimation_setup`, `_bm_show_table`."""

    def _page_validation(self):
        self._cv_geo = self._cv_grade = None
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)

        box = QGroupBox("Geological Model")
        f = QFormLayout(box)
        self.cv_geo_scheme = self._reg("cv.geo.scheme", QComboBox())
        fill_combo(self.cv_geo_scheme, list(GEO_SCHEMES))
        self.cv_geo_k = self._reg("cv.geo.k", QSpinBox())
        self.cv_geo_k.setRange(2, 100)
        self.cv_geo_k.setValue(5)
        f.addRow("Scheme", self.cv_geo_scheme)
        f.addRow("Folds (k)", self.cv_geo_k)
        hint = QLabel("Uses the chronology, contact types, faults, structural data, interpretation, resolution and "
                      "smoothing of Geological Models.")
        hint.setWordWrap(True)
        f.addRow(hint)
        f.addRow(self._btn("Validate Geological Model", self.on_validate_geology))
        self.cv_geo_view = QComboBox()
        fill_combo(self.cv_geo_view, list(GEO_VIEWS))
        self.cv_geo_view.currentIndexChanged.connect(lambda _=0: self._cv_show_geo(False))
        f.addRow("Report", self.cv_geo_view)
        f.addRow(self._btn("Show Report Table", lambda: self._cv_show_geo(True)))
        f.addRow(self._btn("Show Mismatches in 3D", self.on_show_mismatches,
                           "Red segments where the predicted unit differs from the logged one"))
        f.addRow(self._btn("Export Geology Report (CSV)", self.on_export_geo_report))
        self.cv_geo_info = mark_dynamic(QLabel(""))
        self.cv_geo_info.setWordWrap(True)
        f.addRow(self.cv_geo_info)
        lay.addWidget(box)

        box = QGroupBox("Grade Estimate")
        f = QFormLayout(box)
        self.cv_grade_scheme = self._reg("cv.grade.scheme", QComboBox())
        fill_combo(self.cv_grade_scheme, list(GRADE_SCHEMES))
        self.cv_grade_k = self._reg("cv.grade.k", QSpinBox())
        self.cv_grade_k.setRange(2, 100)
        self.cv_grade_k.setValue(5)
        f.addRow("Scheme", self.cv_grade_scheme)
        f.addRow("Folds (k)", self.cv_grade_k)
        hint = QLabel("Uses the assay fields, method (IDW, nearest neighbour or kriging), search, composites and domain "
                      "restriction of Block Models.")
        hint.setWordWrap(True)
        f.addRow(hint)
        f.addRow(self._btn("Cross-validate Grades", self.on_validate_grades))
        self.cv_grade_view = QComboBox()
        fill_combo(self.cv_grade_view, list(GRADE_VIEWS))
        self.cv_grade_view.currentIndexChanged.connect(lambda _=0: self._cv_show_grade(False))
        f.addRow("Report", self.cv_grade_view)
        f.addRow(self._btn("Show Report Table", lambda: self._cv_show_grade(True)))
        f.addRow(self._btn("Plot Measured vs Predicted", self.on_plot_validation))
        f.addRow(self._btn("Export Grade Report (CSV)", self.on_export_grade_report))
        self.cv_grade_info = mark_dynamic(QLabel(""))
        self.cv_grade_info.setWordWrap(True)
        f.addRow(self.cv_grade_info)
        lay.addWidget(box)
        return page

    # ------------------------------------------------------------ geology
    @guard
    def on_validate_geology(self):
        d = self._require_drill()
        if not d.geology:
            raise UserError("No geology intervals - load Geology and press Get Data.")
        order = self._order()
        if len(order) < 2:
            raise UserError("The Chronology list needs at least two units.")
        scheme, k = self.cv_geo_scheme.currentData(), self.cv_geo_k.value()
        bounds = d.bounds()
        diag = math.sqrt((bounds[1] - bounds[0]) ** 2 + (bounds[3] - bounds[2]) ** 2 + (bounds[5] - bounds[4]) ** 2)
        res, smooth = ctext(self.res_combo), self.smooth_combo.currentData()
        rbf_mode = self.rbf_combo.currentData() or "auto"
        controls = self._interp_controls(order)
        structures, weight = self._structures(bounds)
        faults, types = self._model_faults(), self._contact_model(order)
        extension = self.ct_extension.value()

        def work(progress, cancelled):
            def fit(train, held):
                measured = [m for m in structures if m.source not in held] if structures else None
                if types is not None:
                    model = contacts.Classifier(
                        contacts.hole_logs(train), order, types, bounds, res, smooth, cancelled=cancelled,
                        controls=controls, rbf_mode=rbf_mode, structures=measured, structure_weight=weight,
                        faults=faults, extension=extension)
                else:
                    samples = train.sample_geology(max(0.5, diag / 150.0), allowed=set(order))
                    model = modelling.StratigraphicClassifier(
                        samples, order, bounds, res, smooth, cancelled=cancelled, controls=controls,
                        rbf_mode=rbf_mode, structures=measured, structure_weight=weight, faults=faults)
                return lambda points: model.classify(points, cancelled=cancelled)

            try:
                return validation.geology_validation(d, order, fit, scheme, k, max(0.25, diag / 600.0), progress,
                                                     cancelled)
            except ValueError as exc:
                raise UserError(str(exc)) from exc

        def done(report):
            for note in accel.pop_notes():
                QgsMessageLog.logMessage(note, LOG_TAG, lvl("Warning"))
            if report["accuracy"] is None:
                raise UserError("The model could not be fitted in any fold - there is too little data.")
            report["scheme_name"] = next(t for t, value in GEO_SCHEMES if value == report["scheme"])
            self._cv_geo = report
            self.viewer.remove_group(GROUP)
            self._refresh_lists()
            self._cv_show_geo(True)
            if report["failed"]:
                self.msg("%d holes could not be validated (too little data left in their fold)."
                         % len(report["failed"]), "Warning")
            self.msg("Geological model: %.1f percent of the logged length is predicted correctly."
                     % (100.0 * report["accuracy"]), "Success")

        self._run("Validating the geological model", work, done)

    def _cv_geo_table(self, view):
        """(headers, rows) of one view of the geology report."""
        r = self._cv_geo
        if view == "Intervals":
            return (["HoleID", "From", "To", "Logged unit", "Predicted unit", "Correct %"],
                    [[h, f, t, u, p, 100.0 * share] for h, f, t, u, p, share, _n in r["intervals"]])
        if view == "Contacts":
            return (["HoleID", "Logged depth", "Upper unit", "Lower unit", "Depth error (predicted - logged)"],
                    [[h, d, up, low, "not predicted" if e is None else e] for h, d, up, low, e in r["contacts"]])
        if view == "Confusion":
            total = r["length"] or 1.0
            return (["Logged unit", "Predicted unit", "Length (m)", "Share %"],
                    [[u, p, m, 100.0 * m / total] for (u, p), m in sorted(r["confusion"].items())])
        rows = [["All units", r["length"], None, 100.0 * r["accuracy"], None]]
        for unit, (logged, predicted, correct) in sorted(r["units"].items()):
            rows.append([unit, logged, predicted, 100.0 * correct / logged if logged else None,
                         100.0 * correct / predicted if predicted else None])
        errors = [abs(e) for *_rest, e in r["contacts"] if e is not None]
        rows.append(["Contacts found", len(errors), len(r["contacts"]), None, None])
        rows.append(["Mean contact depth error (m)", math.fsum(errors) / len(errors) if errors else None, None, None,
                     None])
        return ["Unit", "Logged (m)", "Predicted (m)", "Found %", "Precision %"], rows

    def _cv_show_geo(self, switch):
        """switch: the button was pressed; a change of the combo only redraws an existing report."""
        if self._cv_geo is None:
            if switch:
                self.msg("Run Validate Geological Model first.", "Warning", dialog=True)
            return
        headers, rows = self._cv_geo_table(ctext(self.cv_geo_view))
        labels = ("All units", "Contacts found", "Mean contact depth error (m)", "not predicted")
        rows = [[tr(v) if isinstance(v, str) and v in labels else v for v in row] for row in rows]
        r = self._cv_geo
        self._bm_show_table([tr(h) for h in headers], rows,
                            tr_msg("Validation of the geological model - %s" % tr(r["scheme_name"])))
        self.cv_geo_info.setText(tr_msg("%d holes, %d folds, %.1f percent correct" % (
            len(r["holes"]), r["folds"], 100.0 * r["accuracy"])))

    @guard
    def on_show_mismatches(self):
        if self._cv_geo is None:
            raise UserError("Run Validate Geological Model first.")
        segments = []
        for hole, start, end in self._cv_geo["mismatch"]:
            path = self.drill.trajectories[hole].path_between(start, end)
            segments += [(a, b, MISMATCH_COLOR) for a, b in zip(path, path[1:], strict=False)]
        self.viewer.remove_group(GROUP)
        if segments:
            self._add_object(SceneObject("Validation mismatches", GROUP, [], [], segs=segments, seg_width=6.0),
                             fit=False)
        self._refresh_lists()
        if not segments:
            self.msg("The model predicts every tested sample correctly.", "Success")
        self.tabs.setCurrentIndex(0)

    @guard
    def on_export_geo_report(self):
        if self._cv_geo is None:
            raise UserError("Run Validate Geological Model first.")
        self._cv_export("geology_validation.csv", [self._cv_geo_table(v) for v in GEO_VIEWS],
                        ["Scheme: %s, folds: %d" % (self._cv_geo["scheme_name"], self._cv_geo["folds"])]
                        + ["Not validated: %s" % h for h in self._cv_geo["failed"]])

    def _cv_export(self, name, tables, notes):
        """The first table with its notes, the further ones below it, in one CSV file."""
        path, _ = QFileDialog.getSaveFileName(self, tr("Export validation report"), name, "CSV (*.csv)")
        if not path:
            return
        headers, rows = tables[0]
        for more_headers, more_rows in tables[1:]:
            rows = rows + [[], list(more_headers)] + more_rows
        with file_errors():
            bm.export_report_csv(path, headers, rows, notes)
        self.msg("Validation report saved: %s" % path, "Success")

    # ------------------------------------------------------------ grades
    @guard
    def on_validate_grades(self):
        d = self._require_drill()
        jobs, run, method = self._bm_estimation_setup(d)
        scheme, k = self.cv_grade_scheme.currentData(), self.cv_grade_k.value()

        def work(progress, cancelled):
            out = {}
            for number, (attr, samples, support) in enumerate(jobs):
                def step(p, number=number):
                    progress((number + p) / len(jobs))

                def estimate(targets, train, field):
                    run(targets, train, field, None, cancelled)

                try:
                    out[attr] = validation.grade_validation(samples, support.holes, estimate, scheme, k, step,
                                                            cancelled)
                except ValueError as exc:
                    raise UserError(str(exc)) from exc
            return out

        def done(results):
            for note in accel.pop_notes():
                QgsMessageLog.logMessage(note, LOG_TAG, lvl("Warning"))
            name = next(t for t, value in GRADE_SCHEMES if value == scheme)
            self._cv_grade = {"results": results, "method": method, "scheme_name": name}
            if not any(row[6] is not None for rows in results.values() for row in rows):
                raise UserError("No sample could be estimated - increase the search radius or lower Min Samples.")
            self._cv_show_grade(True)
            self.msg("Cross-validation of %d grade attributes finished." % len(results), "Success")

        self._run("Cross-validating grades", work, done)

    def _cv_grade_table(self, view):
        results = self._cv_grade["results"]
        if view == "Samples":
            return (["Attribute", "HoleID", "X", "Y", "Z", "Unit", "Measured", "Predicted", "Error"],
                    [[attr, h, x, y, z, unit, actual, guess, None if guess is None else guess - actual]
                     for attr, rows in results.items() for h, x, y, z, unit, actual, guess, _kv in rows])
        if view == "By unit":
            out = []
            for attr, rows in results.items():
                for unit in sorted({r[4] for r in rows}):
                    s = validation.grade_statistics([r for r in rows if r[4] == unit])
                    out.append([attr, unit or "(none)"] + [s[k] for k, _ in STATISTICS[:9]])
            return ["Attribute", "Unit"] + [title for _, title in STATISTICS[:9]], out
        stats_of = {attr: validation.grade_statistics(rows) for attr, rows in results.items()}
        return (["Statistic"] + list(results),
                [[title] + [stats_of[attr][key] for attr in results] for key, title in STATISTICS])

    def _cv_show_grade(self, switch):
        if self._cv_grade is None:
            if switch:
                self.msg("Run Cross-validate Grades first.", "Warning", dialog=True)
            return
        headers, rows = self._cv_grade_table(ctext(self.cv_grade_view))
        titles = {title for _, title in STATISTICS}
        rows = [[tr(v) if isinstance(v, str) and v in titles else v for v in row] for row in rows]
        info = self._cv_grade
        self._bm_show_table([tr(h) for h in headers], rows, tr_msg(
            "Cross-validation of %s - %s" % (tr(info["method"]), tr(info["scheme_name"]))))
        first = validation.grade_statistics(next(iter(info["results"].values())))
        self.cv_grade_info.setText(tr_msg("%d samples estimated, RMSE %g" % (first["n"], first["rmse"] or 0.0)))

    @guard
    def on_plot_validation(self):
        if self._cv_grade is None:
            raise UserError("Run Cross-validate Grades first.")
        attr, rows = next(iter(self._cv_grade["results"].items()))
        pairs = [(r[6], r[5]) for r in rows if r[6] is not None]
        if len(pairs) < 2:
            raise UserError("Fewer than two samples were estimated - nothing to plot.")
        xs, ys = [p for p, _ in pairs], [a for _, a in pairs]
        self.chart.set_scatter(xs, ys, stats.linear_fit(xs, ys), tr_msg("Predicted %s" % attr),
                               tr_msg("Measured %s" % attr))
        self.tabs.setCurrentIndex(2)

    @guard
    def on_export_grade_report(self):
        if self._cv_grade is None:
            raise UserError("Run Cross-validate Grades first.")
        self._cv_export("grade_validation.csv", [self._cv_grade_table(v) for v in GRADE_VIEWS],
                        ["Method: %s" % self._cv_grade["method"], "Scheme: %s" % self._cv_grade["scheme_name"]])
