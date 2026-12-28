"""Interpretation in 2D sections (mixed into the main window): the geologist clicks unit points and draws control
lines of unit boundaries (contacts) in the section; they are converted to 3D, saved in the QGIS project, shown in the
3D scene and used as extra control points of the implicit model (geological model, lithology body, block lithology)."""
from qgis.core import QgsProject
from qgis.PyQt.QtWidgets import QCheckBox, QComboBox, QFormLayout, QGroupBox, QLabel, QMessageBox

from ..core import interpretation
from ..core.i18n import tr, tr_msg
from .combo_i18n import Raw, ctext, fill_combo, find_value
from .flow_layout import FlowLayout
from .common import UserError, guard
from .retranslate import mark_dynamic
from .viewer3d import SceneObject

PROJECT_SCOPE = "implicit_modeller"
PROJECT_KEY = "interpretations"
GROUP = "interpretation"
CONTACT_COLOR = (230, 120, 0)
MODES = (("Off", "off"), ("Unit point", "point"), ("Contact point / line", "line"))
MARK_SIZE = 0.008                      # size of the 3D cross relative to the scene extent


class InterpretationMixin:
    """Expects `view2d`, `viewer`, `chrono`, `drill`, `lith_colors`, `_btn`, `_reg`, `msg`, `_current_section`."""

    # ------------------------------------------------------------ build
    def _interpretation_toolbar(self):
        row = FlowLayout()
        row.addWidget(QLabel("Interpret"))
        self.interp_mode = QComboBox()
        fill_combo(self.interp_mode, [(label, key) for label, key in MODES])
        self.interp_mode.setToolTip("Click in the section to add a unit point or the vertices of a contact line "
                                    "(double click, right click or Enter finishes the line, Backspace removes the last "
                                    "vertex, Esc cancels). Dragging still pans the view.")
        self.interp_mode.currentIndexChanged.connect(lambda _=0: self._interp_mode_changed())
        self.interp_upper = QComboBox()
        self.interp_lower = QComboBox()
        self.interp_upper.setToolTip("Unit of the point, or the upper (younger) unit of the contact")
        self.interp_lower.setToolTip("The lower (older) unit of the contact")
        row.addWidget(self.interp_mode)
        self.interp_unit_label = QLabel("Unit")
        self.interp_lower_label = QLabel("below")
        self.interp_finish_btn = self._btn("Finish Line", self._interp_finish, "Finishes the contact line that is being drawn")
        self.interp_delete_btn = self._btn("Delete Last", self.on_interp_delete_last,
                                           "Deletes the last interpretation you added")
        for wdg in (self.interp_unit_label, self.interp_upper, self.interp_lower_label, self.interp_lower,
                    self.interp_finish_btn, self.interp_delete_btn):
            row.addWidget(wdg)
        self.interpretations = []
        return row

    def _page_interpretation(self):
        box = QGroupBox("Interpretation Points")
        f = QFormLayout(box)
        self.interp_use = self._reg("interp.use", QCheckBox("Use the interpretation in the model"))
        self.interp_use.setChecked(True)
        self.interp_use.setToolTip("The points and contact lines drawn in 2D sections become extra control points of the "
                                   "implicit model (they are never thinned out). Geological Model, Lithology Body and "
                                   "the block lithology (Assign Geology) use them.")
        self.interp_info = mark_dynamic(QLabel(""))
        self.interp_info.setWordWrap(True)
        how = QLabel("Draw them in a 2D section: choose Interpret > Unit point or Contact point / line.")
        how.setWordWrap(True)
        f.addRow(how)
        f.addRow(self.interp_use)
        f.addRow(self.interp_info)
        f.addRow(self._btn("Clear Interpretation", self.on_interp_clear, "Deletes all interpretation points and lines"))
        return box

    # ------------------------------------------------------------ units
    def _interp_units(self):
        names = [self.chrono.item(i).text() for i in range(self.chrono.count())]
        if len(names) < 2 and self.drill is not None:
            names = list(self.drill.lithologies)
        return names

    def _interp_refresh_units(self):
        if not hasattr(self, "interp_upper"):
            return
        names = self._interp_units()
        for combo in (self.interp_upper, self.interp_lower):
            keep = ctext(combo)
            fill_combo(combo, [Raw(n) for n in names])
            i = find_value(combo, keep)
            combo.setCurrentIndex(i if i >= 0 else (1 if combo is self.interp_lower and len(names) > 1 else 0))
        self._interp_mode_changed()

    def _interp_mode_changed(self):
        mode = self.interp_mode.currentData() or "off"
        contact, active = mode == "line", mode != "off"
        for wdg in (self.interp_unit_label, self.interp_upper, self.interp_delete_btn):
            wdg.setVisible(active)                      # the unit choice is only needed while interpreting
        for wdg in (self.interp_lower, self.interp_lower_label, self.interp_finish_btn):
            wdg.setVisible(contact)
        self.view2d.set_mode(mode)

    # ------------------------------------------------------------ clicking
    def _interp_section(self):
        sec = self._current_section()
        if sec is None:
            raise UserError("There is no section - create one first.")
        return sec

    @guard
    def _on_interp_point(self, u, z):
        sec = self._interp_section()
        unit = ctext(self.interp_upper)
        if not unit:
            raise UserError("Choose the unit first (load Geology and press Get Data).")
        self._interp_add("point", [unit], [sec.to_world(u, z)], sec.name)

    @guard
    def _on_interp_line(self, points):
        sec = self._interp_section()
        upper, lower = ctext(self.interp_upper), ctext(self.interp_lower)
        if not upper or not lower:
            raise UserError("Choose both units of the contact first (load Geology and press Get Data).")
        if upper == lower:
            raise UserError("A contact needs two different units - choose the upper and the lower unit.")
        self._interp_add("contact", [upper, lower], [sec.to_world(u, z) for u, z in points], sec.name)

    def _interp_finish(self):
        if self.view2d.finish_line() == 0:
            self.msg("There is no contact line being drawn - choose Interpret > Contact point / line and click in the "
                     "section.", "Info")

    def _interp_add(self, kind, units, points, section):
        try:
            item = interpretation.make_item(kind, units, points, section, interpretation.next_id(self.interpretations))
        except ValueError as exc:
            raise UserError(str(exc)) from exc
        if len(self.interpretations) >= interpretation.MAX_ITEMS:
            raise UserError("There are too many interpretation items - clear some first.")
        self.interpretations.append(item)
        self._interp_changed()
        self.msg("Interpretation added: %s" % self._item_label(item), "Success")

    @staticmethod
    def _item_label(item):
        return item["units"][0] if item["kind"] == "point" else "%s / %s" % tuple(item["units"])

    @guard
    def on_interp_delete_last(self):
        if not self.interpretations:
            raise UserError("There is no interpretation to delete.")
        gone = self.interpretations.pop()
        self._interp_changed()
        self.msg("Interpretation deleted: %s" % self._item_label(gone), "Success")

    @guard
    def on_interp_clear(self):
        if not self.interpretations:
            return
        if QMessageBox.question(self, tr("Clear Interpretation"),
                                tr_msg("Delete all %d interpretation items?" % len(self.interpretations))) \
                != QMessageBox.StandardButton.Yes:
            return
        self.interpretations = []
        self._interp_changed()

    # ------------------------------------------------------------ state, project, scene
    def _interp_changed(self, refresh=True, store=True):
        if store:
            self._interp_store()
        self._interp_scene()
        if refresh:
            self._refresh_2d()
        n_points = sum(1 for i in self.interpretations if i["kind"] == "point")
        n_contacts = len(self.interpretations) - n_points
        self.interp_info.setText(tr_msg("%d unit points, %d contact lines" % (n_points, n_contacts)))

    def _interp_store(self):
        QgsProject.instance().writeEntry(PROJECT_SCOPE, PROJECT_KEY, interpretation.dumps(self.interpretations))

    def _interp_load(self):
        res = QgsProject.instance().readEntry(PROJECT_SCOPE, PROJECT_KEY, "")
        text = res[0] if isinstance(res, tuple) and res else ""
        self.interpretations = interpretation.loads(text if isinstance(text, str) else "")
        self._interp_scene()
        if hasattr(self, "interp_info"):
            self._interp_changed(refresh=bool(self.interpretations), store=False)

    def _on_project_read_interp(self, *_):
        self._interp_load()

    def _interp_scene(self):
        """The interpretation as small crosses and lines in the 3D scene (one object)."""
        self.viewer.remove_group(GROUP)
        if self.interpretations:
            b = self.viewer.scene_bounds()
            size = MARK_SIZE * max((b[1] - b[0], b[3] - b[2], b[5] - b[4])) if b else 1.0
            size = max(size, 1e-6)
            segs = []
            for it in self.interpretations:
                rgb = tuple(self.lith_colors.get(it["units"][0], (60, 60, 60))) if it["kind"] == "point" else CONTACT_COLOR
                pts = [tuple(p) for p in it["points"]]
                for x, y, z in pts:
                    for dx, dy, dz in ((size, 0, 0), (0, size, 0), (0, 0, size)):
                        segs.append(((x - dx, y - dy, z - dz), (x + dx, y + dy, z + dz), rgb))
                if it["kind"] == "contact":
                    segs.extend((a, c, rgb) for a, c in zip(pts, pts[1:], strict=False))
            self.viewer.add_object(SceneObject("Interpretation", GROUP, segs=segs, color=CONTACT_COLOR, seg_width=3.0))
        self._refresh_lists()

    def _interp_for_view(self, sec):
        """[(kind, label, [(u, z)], rgb)] - the interpretation near the section (within the drillhole buffer)."""
        out = []
        for it in self.interpretations:
            pts = interpretation.in_section(sec, it, self.buffer_spin.value())
            if not pts:
                continue
            rgb = tuple(self.lith_colors.get(it["units"][0], (60, 60, 60))) if it["kind"] == "point" else CONTACT_COLOR
            out.append((it["kind"], self._item_label(it), pts, rgb))
        return out

    # ------------------------------------------------------------ use in the model
    def _interp_controls(self, order=None):
        """The interpretation items for a model, or None (switched off / nothing drawn). `order` is the chronology:
        items with a unit that is not in it are reported and left out."""
        if not self.interp_use.isChecked() or not self.interpretations:
            return None
        items = self.interpretations
        if order is not None:
            known = set(order)
            usable = [i for i in items if all(u in known for u in i["units"])]
            if len(usable) < len(items):
                self.msg("%d interpretation items use units that are not in the chronology and are ignored."
                         % (len(items) - len(usable)), "Warning")
            items = usable
        if items:
            self.msg("The model uses %d interpretation items as control points." % len(items), "Info")
        return [dict(i) for i in items] or None

    def _interp_body_extra(self, lith, bounds):
        """Control points [(xyz, [label])] of the interpretation for the single body of one lithology."""
        items = self._interp_controls()
        if not items:
            return None
        xmin, xmax, ymin, ymax, zmin, zmax = bounds
        step = max(xmax - xmin, ymax - ymin, zmax - zmin, 1e-9) / 80.0
        pts, _skipped = interpretation.control_points(
            items, lambda kind, units: [interpretation.body_label(lith, kind, units)], step)
        return pts
