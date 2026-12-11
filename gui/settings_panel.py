"""Settings card (left panel, below Charts): language and general preferences.

Everything is stored in the QGIS user profile (QgsSettings, key prefix 'ImplicitModeller/') the moment it is
changed and restored the next time the plugin starts. The settings of the current project (layers, fields,
colours...) are separate: they live in the JSON file of the Save / Open buttons."""
import os

from qgis.core import QgsSettings
from qgis.PyQt.QtCore import QLocale, QUrl
from qgis.PyQt.QtGui import QColor, QDesktopServices
from qgis.PyQt.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel,
                                 QLineEdit, QMessageBox, QPushButton, QSpinBox, QVBoxLayout, QWidget)

from ..core import accel
from ..core.i18n import LANGUAGES, get_language, set_language, tr, tr_msg
from .combo_i18n import add_item, ctext, select_value
from .common import UserError, guard
from .retranslate import mark_dynamic

PREFIX = "ImplicitModeller/"
DEFAULTS = {
    "language": "en",            # 'auto' (follow QGIS), 'en' or 'cs'
    "remember_theme": True, "theme": "Light", "bg_color": "",
    "remember_geometry": True,
    "remember_dir": True, "last_dir": "", "default_dir": "",
    "use_numpy": True, "rotation_tris": 12000,
    "msg_duration": 8, "show_success": True,
}


def plugin_version():
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "metadata.txt")
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("version="):
                    return line.split("=", 1)[1].strip()
    except OSError:
        return "?"
    return "?"


def resolve_language(code):
    """'auto' follows the QGIS user locale (Czech -> 'cs'), anything unknown becomes English."""
    if code == "auto":
        locale = str(QgsSettings().value("locale/userLocale", "") or QLocale().name())
        code = "cs" if locale.lower().startswith("cs") else "en"
    return code if code in LANGUAGES else "en"


HELP_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "HELP.md")      # next to the plugin


class SettingsMixin:
    """Settings tab and persistence; expects the host window to provide viewer, tabs, theme_combo, bg_button, msg."""

    # ------------------------------------------------------------ storage
    def _setting(self, key):
        default = DEFAULTS[key]
        value = QgsSettings().value(PREFIX + key, default)
        if isinstance(default, bool):
            return str(value).lower() in ("true", "1")
        if isinstance(default, int):
            try:
                return int(value)
            except (TypeError, ValueError):
                return default
        return str(value) if value is not None else default

    def _store(self, key, value):
        if not getattr(self, "_loading_settings", False):
            QgsSettings().setValue(PREFIX + key, value)

    def _start_dir(self):
        """Folder offered first in file dialogs: the default folder, else the last used one."""
        d = self.set_default_dir.text().strip()
        if d and os.path.isdir(d):
            return d
        return self._last_dir if self._last_dir and os.path.isdir(self._last_dir) else ""

    def _start_path(self, filename):
        return os.path.join(self._start_dir(), filename) if self._start_dir() else filename

    def _remember_dir(self, path):
        """Remembers the folder of a chosen file (and stores it when 'remember the last folder' is on)."""
        self._last_dir = path if os.path.isdir(path) else os.path.dirname(path)
        if self.set_remember_dir.isChecked():
            self._store("last_dir", self._last_dir)

    # ------------------------------------------------------------ UI
    @guard
    def on_open_help(self):
        """Opens the user guide shipped with the plugin."""
        if not os.path.isfile(HELP_PATH):
            raise UserError("The help file HELP.md was not found in the plugin folder: %s" % HELP_PATH)
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(HELP_PATH)):
            self.msg("HELP.md could not be opened automatically - open it from: %s" % HELP_PATH, "Warning")

    def _build_settings_tab(self):
        page = QWidget()
        outer = QVBoxLayout(page)

        general = QGroupBox("General")
        f = QFormLayout(general)
        self.set_lang = QComboBox()
        add_item(self.set_lang, "Automatic (QGIS language)", "auto")
        for code, native in LANGUAGES.items():
            add_item(self.set_lang, native, code)
        self.set_lang.currentIndexChanged.connect(lambda _=0: self._on_language_changed())
        f.addRow("Language", self.set_lang)
        self.set_remember_theme = QCheckBox("Remember theme and background color")
        self.set_remember_theme.toggled.connect(self._on_remember_theme)
        f.addRow(self.set_remember_theme)
        self.set_remember_geometry = QCheckBox("Remember window size and position")
        self.set_remember_geometry.toggled.connect(lambda on: self._store("remember_geometry", on))
        f.addRow(self.set_remember_geometry)
        self.set_remember_dir = QCheckBox("Remember the last used folder")
        self.set_remember_dir.toggled.connect(self._on_remember_dir)
        f.addRow(self.set_remember_dir)
        row = QHBoxLayout()
        self.set_default_dir = QLineEdit()
        self.set_default_dir.setToolTip("Folder offered first in the open/save dialogs (empty = last used or home)")
        self.set_default_dir.editingFinished.connect(lambda: self._store("default_dir", self.set_default_dir.text().strip()))
        browse = QPushButton("Browse...")
        browse.clicked.connect(lambda checked=False: self._on_browse_default_dir())
        clear = QPushButton("Clear")
        clear.clicked.connect(lambda checked=False: self._on_clear_default_dir())
        row.addWidget(self.set_default_dir, 1)
        row.addWidget(browse)
        row.addWidget(clear)
        f.addRow("Default folder", row)
        outer.addWidget(general)

        perf = QGroupBox("Performance")
        f = QFormLayout(perf)
        self.np_check = QCheckBox("Use NumPy when available (faster, more points)")
        self.np_check.setEnabled(accel.numpy_available())
        self.np_check.setToolTip("NumPy ships with QGIS. On any error the computation is repeated automatically in pure Python."
                                 if accel.numpy_available() else "NumPy is not available - pure Python is used.")
        self.np_check.toggled.connect(self._on_numpy)
        f.addRow(self.np_check)
        self.set_rot = QSpinBox()
        self.set_rot.setRange(1000, 100000)
        self.set_rot.setSingleStep(1000)
        self.set_rot.setToolTip("Maximum number of triangles drawn while the 3D view is being rotated (fewer = smoother, coarser)")
        self.set_rot.valueChanged.connect(self._on_rotation_tris)
        f.addRow("Max triangles while rotating", self.set_rot)
        outer.addWidget(perf)

        msgs = QGroupBox("Messages")
        f = QFormLayout(msgs)
        self.set_dur = QSpinBox()
        self.set_dur.setRange(1, 60)
        self.set_dur.setToolTip("How long messages stay in the QGIS message bar")
        self.set_dur.valueChanged.connect(lambda v: self._store("msg_duration", v))
        f.addRow("Message duration (s)", self.set_dur)
        self.set_success = QCheckBox("Show success messages")
        self.set_success.toggled.connect(lambda on: self._store("show_success", on))
        f.addRow(self.set_success)
        outer.addWidget(msgs)

        helpbox = QGroupBox("Help")
        hv = QVBoxLayout(helpbox)
        hlabel = QLabel("The user guide (HELP.md) describes every card, the supported data formats and a recommended "
                        "workflow.")
        hlabel.setWordWrap(True)
        hv.addWidget(hlabel)
        open_help = QPushButton("Open Help")
        open_help.setToolTip("Opens HELP.md (in English) in the program your system uses for Markdown files")
        open_help.clicked.connect(lambda checked=False: self.on_open_help())
        hv.addWidget(open_help)
        outer.addWidget(helpbox)

        maint = QGroupBox("Maintenance")
        v = QVBoxLayout(maint)
        reset = QPushButton("Reset all settings to defaults")
        reset.clicked.connect(lambda checked=False: self.on_reset_settings())
        v.addWidget(reset)
        outer.addWidget(maint)

        note = QLabel("Settings are stored in your QGIS user profile and restored the next time the plugin starts.")
        note.setWordWrap(True)
        outer.addWidget(note)
        self.set_version = mark_dynamic(QLabel(""))
        outer.addWidget(self.set_version)
        outer.addStretch(1)
        return page          # lives in the left accordion, which already scrolls

    # ------------------------------------------------------------ load / apply
    def _load_settings(self):
        """Fills the controls from the stored settings and applies them (language, theme, window, ...)."""
        self._loading_settings = True
        try:
            code = self._setting("language")
            self.set_lang.setCurrentIndex(max(0, self.set_lang.findData(code if code in ("auto", "en", "cs") else "en")))
            self.set_remember_theme.setChecked(self._setting("remember_theme"))
            self.set_remember_geometry.setChecked(self._setting("remember_geometry"))
            self.set_remember_dir.setChecked(self._setting("remember_dir"))
            self.set_default_dir.setText(self._setting("default_dir"))
            self.np_check.setChecked(self._setting("use_numpy") and accel.numpy_available())
            self.set_rot.setValue(max(1000, min(100000, self._setting("rotation_tris"))))
            self.set_dur.setValue(max(1, min(60, self._setting("msg_duration"))))
            self.set_success.setChecked(self._setting("show_success"))
            if self.set_remember_dir.isChecked():
                self._last_dir = self._setting("last_dir")
            accel.set_enabled(self.np_check.isChecked())
            self.viewer.fast_max_tris = self.set_rot.value()
            self.msg_duration = self.set_dur.value()
            self.show_success = self.set_success.isChecked()
            self._apply_language(self._setting("language"))
            theme = self._setting("theme") if self.set_remember_theme.isChecked() else "Light"
            select_value(self.theme_combo, theme if theme in ("Light", "Dark") else "Light")
            self.on_theme(ctext(self.theme_combo))
            color = QColor(self._setting("bg_color")) if self.set_remember_theme.isChecked() else QColor()
            if color.isValid():
                self.bg_button.set_color(color)
            if self.set_remember_geometry.isChecked():
                geometry = QgsSettings().value(PREFIX + "geometry")
                if geometry:
                    self.restoreGeometry(geometry)
        finally:
            self._loading_settings = False

    def _apply_language(self, code):
        set_language(resolve_language(code))
        self.retranslate_ui()

    def _save_geometry(self):
        if self.set_remember_geometry.isChecked():
            QgsSettings().setValue(PREFIX + "geometry", self.saveGeometry())

    # ------------------------------------------------------------ handlers
    @guard
    def _on_language_changed(self):
        code = self.set_lang.currentData()
        self._store("language", code)
        self._apply_language(code)
        if not getattr(self, "_loading_settings", False):
            name = LANGUAGES.get(get_language(), "English")
            self.msg(tr_msg("Language set to %s." % name), "Info")

    def _on_remember_theme(self, on):
        self._store("remember_theme", on)
        if on:
            self._store("theme", ctext(self.theme_combo))
            self._store("bg_color", self.bg_button.color().name())

    def _on_remember_dir(self, on):
        self._store("remember_dir", on)
        self._store("last_dir", self._last_dir if on else "")

    def _on_numpy(self, on):
        accel.set_enabled(on)
        self._store("use_numpy", on)

    def _on_rotation_tris(self, value):
        self.viewer.fast_max_tris = value
        self._store("rotation_tris", value)

    @guard
    def _on_browse_default_dir(self):
        path = QFileDialog.getExistingDirectory(self, tr("Choose a folder"), self.set_default_dir.text() or self._last_dir)
        if path:
            self.set_default_dir.setText(path)
            self._store("default_dir", path)

    def _on_clear_default_dir(self):
        self.set_default_dir.clear()
        self._store("default_dir", "")

    @guard
    def on_reset_settings(self):
        if QMessageBox.question(self, tr("Reset settings"), tr("Reset all settings to their defaults?")) \
                != QMessageBox.StandardButton.Yes:
            return
        QgsSettings().remove(PREFIX.rstrip("/"))
        self._last_dir = ""
        self._load_settings()
        self.msg("Settings were reset to the defaults.", "Info")
