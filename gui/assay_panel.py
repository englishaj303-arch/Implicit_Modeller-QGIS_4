"""Several elements at once, detection limits and interval checks (mixed into the main window).

All elements ticked in the Assay Fields are loaded together by Get Data; the active element is switched without
reloading or re-mapping the table. Text results ('<0.01', 'ND') are converted by the detection settings; overlapping
intervals and gaps of the geology and assay tables are reported (Check Intervals) and can be resolved."""
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import QComboBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem

from ..core import assays as assaylib
from ..core.drillholes import DrillholeData
from ..core.i18n import tr, tr_msg
from .combo_i18n import Raw, ctext, fill_combo, find_value
from .common import UserError, guard, make_spin

NEGATIVE_ITEMS = (("Skip (not a grade)", "missing"), ("Below detection limit (limit = |value|)", "bdl"))
OVERLAP_ITEMS = (("Keep and report", "keep"), ("Trim the later interval", "trim"), ("Drop the later interval", "drop"))


class AssayPanelMixin:
    """Expects `assay_layer`, `a_id`, `a_from`, `a_to`, `a_val`, `drill`, `_btn`, `_reg`, `_read`, `_read_tipped`, `msg`."""

    # ------------------------------------------------------------ build (rows of the Assay Fields form)
    def _assay_form_rows(self, f):
        self.a_more = QListWidget()
        self.a_more.setMaximumHeight(80)
        self.a_more.setToolTip("Tick more elements (Au, Ag, Cu ...): all are loaded together by Get Data and you switch "
                               "between them below without mapping the table again")
        self.assay_layer.currentIndexChanged.connect(lambda _=0: self._assay_fill_more())
        self.a_val.currentIndexChanged.connect(lambda _=0: self._assay_fill_more())
        row = QHBoxLayout()
        row.addWidget(self._btn("Tick All Elements", self._assay_tick_all, "Ticks every numeric or text field that is not "
                                "the HoleID, From or To"))
        row.addWidget(self._btn("Clear", self._assay_untick_all))
        self.assay_active = QComboBox()
        self.assay_active.setToolTip("The element used by Plot, Variogram, Compositing and the charts (no reloading)")
        self.assay_active.activated.connect(self._assay_active_chosen)
        f.addRow("More elements", self.a_more)
        f.addRow(row)
        f.addRow("Active element", self.assay_active)
        f.addRow(QLabel("Detection limits: text such as <0.01 is turned into a number"))
        self.det_factor = self._reg("assay.bdlfactor", make_spin(0.0, 1.0, 0.5, 2, 0.1))
        self.det_factor.setToolTip("A result '<0.01' becomes 0.01 x this factor (0.5 = half of the detection limit)")
        self.det_adl = self._reg("assay.adlfactor", make_spin(0.0, 100.0, 1.0, 2, 0.1))
        self.det_adl.setToolTip("A result '>100' becomes 100 x this factor (1 = the upper limit)")
        self.det_neg = self._reg("assay.negative", QComboBox())
        fill_combo(self.det_neg, [(label, key) for label, key in NEGATIVE_ITEMS])
        self.det_default = self._reg("assay.defaultlimit", make_spin(0.0, 1e9, 0.0, 5, 0.01))
        self.det_default.setToolTip("The detection limit for results written only as ND / BDL (0 = such results are skipped)")
        self.det_overlap = self._reg("assay.overlaps", QComboBox())
        fill_combo(self.det_overlap, [(label, key) for label, key in OVERLAP_ITEMS])
        f.addRow("Below detection: factor", self.det_factor)
        f.addRow("Above detection: factor", self.det_adl)
        f.addRow("Negative values", self.det_neg)
        f.addRow("Limit for ND / BDL", self.det_default)
        f.addRow("Overlapping intervals", self.det_overlap)
        f.addRow(self._btn("Check Intervals", self.on_check_intervals,
                           "Lists the overlapping intervals and the gaps of the geology and assay tables (press Get Data "
                           "first; the detection settings apply at Get Data)"))

    # ------------------------------------------------------------ policy and loading
    def _policy(self):
        try:
            return assaylib.DetectionPolicy(self.det_factor.value(), self.det_adl.value(), self.det_neg.currentData(),
                                            self.det_default.value(), self.det_overlap.currentData())
        except ValueError as exc:
            raise UserError(str(exc)) from exc

    def _new_drill(self):
        """An empty DrillholeData with the detection settings of the interface."""
        return DrillholeData(self._policy())

    @staticmethod
    def _same_policy(a, b):
        return (a.bdl_factor, a.adl_factor, a.negative, a.default_limit, a.overlaps) == \
               (b.bdl_factor, b.adl_factor, b.negative, b.default_limit, b.overlaps)

    def _assay_elements(self):
        """[main field] + ticked fields (names of the assay table fields)."""
        main = self._field(self.a_val, "Assay")
        more = [self.a_more.item(i).text() for i in range(self.a_more.count())
                if self.a_more.item(i).checkState() == Qt.CheckState.Checked]
        return [main] + [m for m in more if m != main]

    def _load_assay_table(self, d):
        """Reads the assay table once with every chosen element and adds the analytes to d."""
        layer = self._need(self.assay_layer.layer(), "Assay")
        elements = self._assay_elements()
        names = [self._field(self.a_id, "Assay HoleID"), self._field(self.a_from, "Assay From"),
                 self._field(self.a_to, "Assay To")] + elements
        rows = self._read_tipped(layer, names, (False, True, True) + (False,) * len(elements))
        for k, element in enumerate(elements):
            d.add_analyte(element, [(r[0], r[1], r[2], r[3 + k]) for r in rows], check=(k == 0))

    def _ensure_analyte(self, d, name):
        """Makes sure an element is loaded in d (reads it from the table when it was not ticked before Get Data)."""
        if name in d.analytes:
            return d.analytes[name]
        layer = self._need(self.assay_layer.layer(), "Assay")
        rows = self._read(layer, [self._field(self.a_id, "Assay HoleID"), self._field(self.a_from, "Assay From"),
                                  self._field(self.a_to, "Assay To"), name])
        before = len(d.warnings)
        d.add_analyte(name, rows, check=False)
        for w in d.warnings[before:before + 3]:
            self.msg(w, "Warning")
        if not d.analytes[name]:
            raise UserError("Element %s has no valid numeric intervals." % name)
        self._assay_refresh_active()
        return d.analytes[name]

    def _element_name(self):
        """The active element: the one chosen in 'Active element', else the main Assay field."""
        return ctext(self.assay_active) or self._field(self.a_val, "Assay")

    def _check_policy_current(self, d):
        """Warns when the detection settings changed after Get Data (they apply when the data are read)."""
        if d is not None and not self._same_policy(d.policy, self._policy()):
            self.msg("The detection settings changed after Get Data - press Get Data again to apply them.", "Warning")

    # ------------------------------------------------------------ fields and the active element
    def _assay_fill_more(self):
        layer = self.assay_layer.layer()
        keep = {self.a_more.item(i).text() for i in range(self.a_more.count())
                if self.a_more.item(i).checkState() == Qt.CheckState.Checked}
        self.a_more.clear()
        if layer is None or not hasattr(layer, "fields"):
            return
        skip = {self.a_id.field_name(), self.a_from.field_name(), self.a_to.field_name(), self.a_val.field_name()}
        for fld in layer.fields():
            if fld.name() in skip:
                continue
            it = QListWidgetItem(fld.name())
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if fld.name() in keep else Qt.CheckState.Unchecked)
            self.a_more.addItem(it)

    def _assay_tick_all(self):
        for i in range(self.a_more.count()):
            self.a_more.item(i).setCheckState(Qt.CheckState.Checked)

    def _assay_untick_all(self):
        for i in range(self.a_more.count()):
            self.a_more.item(i).setCheckState(Qt.CheckState.Unchecked)

    def _assay_refresh_active(self):
        """Fills the Active element box with the loaded elements and selects the active one."""
        d = self.drill
        names = d.analyte_names() if d is not None else []
        fill_combo(self.assay_active, [Raw(n) for n in names])
        if d is not None and d.assay_name:
            i = find_value(self.assay_active, d.assay_name)
            self.assay_active.setCurrentIndex(max(0, i))

    @guard
    def _assay_active_chosen(self, _index):
        d = self.drill
        name = ctext(self.assay_active)
        if d is None or name not in d.analytes:
            return
        d.use_analyte(name)
        self.msg("Active element: %s (%d intervals)." % (name, len(d.assays)), "Info")
        self._data_schedule()

    # ------------------------------------------------------------ interval check
    @guard
    def on_check_intervals(self):
        d = self.drill
        if d is None:
            self.on_get_data(then=self.on_check_intervals)
            return
        self._check_policy_current(d)
        rows, summary = [], []
        for table in ("Geology", "Assay"):
            rep = d.interval_reports.get(table)
            if rep is None:
                continue
            summary.append("%s: %d overlaps, %d gaps" % (tr(table), rep["overlaps"], rep["gaps"]))
            for hid, kind, f, t, of, ot in rep["rows"]:
                rows.append([tr(table), hid, tr("overlap") if kind == "overlap" else tr("gap"), f, t, of, ot])
        if not summary:
            raise UserError("There are no geology or assay intervals to check.")
        if not rows:
            self.msg("Intervals checked (%s): no overlaps and no gaps." % "; ".join(summary), "Success")
            return
        self._bm_show_table([tr("Table"), tr("HoleID"), tr("Problem"), tr("From"), tr("To"), tr("Previous from"),
                             tr("Previous to")], rows, tr("Interval check"))
        self.msg("Intervals checked (%s) - see the Tables tab." % "; ".join(summary), "Warning")

    def _assay_summary_text(self, d):
        """Short text for the Data card: intervals, elements and the active one."""
        if len(d.analytes) > 1:
            return tr_msg("%d elements loaded (%s), active: %s" % (len(d.analytes), ", ".join(list(d.analytes)[:6]),
                                                                   d.assay_name))
        return tr_msg("%d intervals loaded" % len(d.assays))
