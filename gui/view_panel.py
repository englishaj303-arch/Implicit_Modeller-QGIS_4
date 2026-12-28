"""Controls of the 3D view (mixed into the main window): depth mode (painter's algorithm / Z-buffer), interactive
X / Y / Z clipping planes, camera bookmarks (saved in the QGIS project and in the settings file) and the export of
the view to an image."""
import os

from qgis.core import QgsProject
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QInputDialog, QLabel, QSlider,
                                 QToolButton, QVBoxLayout, QWidget)

from ..core import viewstate
from ..core.i18n import tr
from .flow_layout import FlowLayout
from .combo_i18n import Raw, ctext, fill_combo
from .common import UserError, file_errors, guard
from .retranslate import mark_dynamic

PROJECT_SCOPE = "implicit_modeller"
PROJECT_KEY = "bookmarks"
AXES = ("X", "Y", "Z")
SLIDER_STEPS = 1000
EXPORT_SCALES = ("1x", "2x", "4x")


class ViewPanelMixin:
    """Expects `viewer` (created later in _build_right), `_reg`, `_btn`, `msg`."""

    # ------------------------------------------------------------ build
    def _build_view_bar(self):
        bar = QWidget()
        lay = QVBoxLayout(bar)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        # one line (wrapping on a narrow window): depth mode, clipping planes, bookmarks, export
        row = FlowLayout()
        depth = QWidget()                                    # a label stays on the line of its control
        depth_row = QHBoxLayout(depth)
        depth_row.setContentsMargins(0, 0, 0, 0)
        depth_row.addWidget(QLabel("Depth"))
        self.depth_combo = self._reg("view.depth", QComboBox())
        fill_combo(self.depth_combo, [("Painter (fast)", "painter"), ("Z-buffer", "zbuffer"),
                                      ("Z-buffer, smooth (2x)", "zbuffer2x")])
        self.depth_combo.setCurrentIndex(1)
        self.depth_combo.setToolTip("Z-buffer: exact depth per pixel - correct contacts of intersecting bodies, "
                                    "boreholes and sections, and exact blending of translucent surfaces (needs NumPy; "
                                    "the painter's algorithm is used while rotating and when the scene is too large)")
        self.depth_combo.currentIndexChanged.connect(lambda _=0: self._depth_changed())
        depth_row.addWidget(self.depth_combo)
        row.addWidget(depth)
        self.btn_clip = QToolButton()
        self.btn_clip.setText("Clip planes")
        self.btn_clip.setCheckable(True)
        self.btn_clip.setToolTip("Show the clipping plane controls (look inside closed bodies)")
        row.addWidget(self.btn_clip)
        clip_row = QWidget()
        clip_lay = QHBoxLayout(clip_row)
        clip_lay.setContentsMargins(0, 0, 0, 0)
        clip_row.setVisible(False)
        self.btn_clip.toggled.connect(clip_row.setVisible)
        self.clip_checks, self.clip_sliders, self.clip_sides, self.clip_labels = [], [], [], []
        for axis, name in enumerate(AXES):
            chk = QCheckBox("Clip " + name)
            chk.setToolTip("Clipping plane perpendicular to the %s axis: look inside closed bodies" % name)
            sld = QSlider(Qt.Orientation.Horizontal)
            sld.setRange(0, SLIDER_STEPS)
            sld.setValue(SLIDER_STEPS // 2)
            sld.setMinimumWidth(70)
            side = QToolButton()
            side.setText(">=")
            side.setCheckable(True)
            side.setToolTip("Which side is kept: larger coordinates (>=) or smaller (<=)")
            lab = mark_dynamic(QLabel(""))
            lab.setMinimumWidth(62)
            chk.toggled.connect(lambda _=False, a=axis: self._clip_changed(a))
            sld.valueChanged.connect(lambda _=0, a=axis: self._clip_changed(a))
            side.toggled.connect(lambda _=False, a=axis: self._clip_changed(a))
            for wdg in (chk, sld, side, lab):
                clip_lay.addWidget(wdg, 1 if wdg is sld else 0)
            self.clip_checks.append(chk)
            self.clip_sliders.append(sld)
            self.clip_sides.append(side)
            self.clip_labels.append(lab)
            clip_lay.addSpacing(6)
        self.clip_outline = self._reg("view.outline", QCheckBox("Cut outline"))
        self.clip_outline.setChecked(True)
        self.clip_outline.setToolTip("Draw a line where a clipping plane cuts a surface")
        self.clip_outline.toggled.connect(lambda on: self.viewer.set_cut_outline(on))
        clip_lay.addWidget(self.clip_outline)
        lay.addLayout(row)
        lay.addWidget(clip_row)
        saved = QWidget()
        saved_row = QHBoxLayout(saved)
        saved_row.setContentsMargins(8, 0, 0, 0)
        saved_row.addWidget(QLabel("Saved views"))
        self.bookmark_combo = QComboBox()
        self.bookmark_combo.setMinimumWidth(150)
        self.bookmark_combo.activated.connect(self._bookmark_chosen)
        saved_row.addWidget(self.bookmark_combo)
        row.addWidget(saved)
        row.addWidget(self._btn("Save View", self.on_save_view, "Saves the camera position and the clipping planes "
                                "under a name (kept in the QGIS project)"))
        row.addWidget(self._btn("Delete View", self.on_delete_view, "Deletes the chosen saved view"))
        self.export_scale = self._reg("view.exportscale", QComboBox())
        fill_combo(self.export_scale, list(EXPORT_SCALES))
        self.export_scale.setToolTip("Image size relative to the 3D view")
        self.export_transparent = self._reg("view.exporttransparent", QCheckBox("Transparent background"))
        row.addWidget(self._btn("Export Image...", self.on_export_view, "Saves the 3D view as a PNG / JPEG image"))
        row.addWidget(self.export_scale)
        row.addWidget(self.export_transparent)
        self.layers_check = self._reg("ui.layers", QCheckBox("Layers"))
        self.layers_check.setToolTip("Shows the lists of the 3D layers and of the sections under the views")
        row.addWidget(self.layers_check)
        self.bookmarks = {}
        self._bookmarks_load()
        QgsProject.instance().readProject.connect(self._on_project_read)
        return bar

    def _view_bar_ready(self):
        """Applies the initial control values to the viewer (called once the viewer exists)."""
        self._depth_changed()
        self.viewer.set_cut_outline(self.clip_outline.isChecked())
        for axis in range(3):
            self._clip_changed(axis)

    # ------------------------------------------------------------ depth and clipping
    def _depth_changed(self):
        self.viewer.set_depth_mode(self.depth_combo.currentData() or "zbuffer")

    def _clip_changed(self, axis):
        on = self.clip_checks[axis].isChecked()
        keep_high = not self.clip_sides[axis].isChecked()
        self.clip_sides[axis].setText(">=" if keep_high else "<=")
        self.viewer.set_clip(axis, on, self.clip_sliders[axis].value() / float(SLIDER_STEPS), keep_high)
        self._clip_labels_refresh()

    def _clip_labels_refresh(self):
        values = self.viewer.clip_values()
        for axis, lab in enumerate(self.clip_labels):
            lab.setText("%.1f" % values[axis] if values[axis] is not None else "")

    # ------------------------------------------------------------ bookmarks
    def _bookmark_items(self, keep=None):
        fill_combo(self.bookmark_combo, ["(none)"] + [Raw(n) for n in sorted(self.bookmarks)])
        i = self.bookmark_combo.findText(keep) if keep else 0
        self.bookmark_combo.setCurrentIndex(max(0, i))

    def _bookmarks_load(self):
        res = QgsProject.instance().readEntry(PROJECT_SCOPE, PROJECT_KEY, "")      # (value, found)
        text = res[0] if isinstance(res, tuple) and res else ""
        self.bookmarks = viewstate.loads(text if isinstance(text, str) else "")
        self._bookmark_items()

    def _on_project_read(self, *_):
        self._bookmarks_load()

    def _bookmarks_store(self):
        QgsProject.instance().writeEntry(PROJECT_SCOPE, PROJECT_KEY, viewstate.dumps(self.bookmarks))

    def _sync_clip_controls(self):
        """Shows the viewer's clipping state in the controls (after a saved view was restored)."""
        for axis, c in enumerate(self.viewer.clip):
            for wdg in (self.clip_checks[axis], self.clip_sliders[axis], self.clip_sides[axis]):
                wdg.blockSignals(True)
            self.clip_checks[axis].setChecked(c["enabled"])
            self.clip_sliders[axis].setValue(int(round(c["frac"] * SLIDER_STEPS)))
            self.clip_sides[axis].setChecked(not c["keep_high"])
            self.clip_sides[axis].setText(">=" if c["keep_high"] else "<=")
            for wdg in (self.clip_checks[axis], self.clip_sliders[axis], self.clip_sides[axis]):
                wdg.blockSignals(False)
        self._clip_labels_refresh()
        if any(c["enabled"] for c in self.viewer.clip):
            self.btn_clip.setChecked(True)                  # a restored view with clipping shows its controls

    def _bookmark_chosen(self, index):
        name = ctext(self.bookmark_combo)
        if index <= 0 or name not in self.bookmarks:
            return
        try:
            self.viewer.set_camera_state(self.bookmarks[name])
        except ValueError:
            self.msg("The saved view '%s' is damaged and was not applied." % name, "Warning")
            return
        self._sync_clip_controls()

    @guard
    def on_save_view(self):
        name, ok = QInputDialog.getText(self, tr("Save View"), tr("Name of the view:"), text=self._next_view_name())
        name = " ".join(name.split())[:viewstate.MAX_NAME] if ok else ""
        if not name:
            return
        if name not in self.bookmarks and len(self.bookmarks) >= viewstate.MAX_BOOKMARKS:
            raise UserError("There are too many saved views - delete some first.")
        self.bookmarks[name] = viewstate.clean_state(self.viewer.camera_state())
        self._bookmarks_store()
        self._bookmark_items(name)
        self.msg("View saved: %s" % name, "Success")

    def _next_view_name(self):
        n = len(self.bookmarks) + 1
        while "View %d" % n in self.bookmarks:
            n += 1
        return "View %d" % n

    @guard
    def on_delete_view(self):
        name = ctext(self.bookmark_combo)
        if name not in self.bookmarks:
            raise UserError("Choose a saved view to delete.")
        del self.bookmarks[name]
        self._bookmarks_store()
        self._bookmark_items()
        self.msg("View deleted: %s" % name, "Success")

    # ------------------------------------------------------------ export image
    @guard
    def on_export_view(self):
        path, _ = QFileDialog.getSaveFileName(self, tr("Export image"), self._start_path("view3d.png"),
                                              "PNG (*.png);;JPEG (*.jpg *.jpeg)")
        if not path:
            return
        if not os.path.splitext(path)[1]:
            path += ".png"
        scale = int(ctext(self.export_scale).rstrip("x") or 1)
        transparent = self.export_transparent.isChecked() and path.lower().endswith(".png")
        with file_errors():
            img = self.viewer.render_image(scale, transparent)
            if not img.save(path):
                raise OSError("the image could not be saved (check the file name and the folder)")
        self.msg("Image exported: %s (%d x %d px)" % (path, img.width(), img.height()), "Success")
