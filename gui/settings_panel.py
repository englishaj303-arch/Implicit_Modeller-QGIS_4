"""Settings card (left panel, below Charts): language and general preferences.

Everything is stored in the QGIS user profile (QgsSettings, key prefix 'ImplicitModeller/') the moment it is
changed and restored the next time the plugin starts. The settings of the current project (layers, fields,
colours...) are separate: they live in the JSON file of the Save / Open buttons."""
import os

from qgis.core import QgsSettings
from qgis.PyQt.QtCore import QLocale, Qt, QUrl
from qgis.PyQt.QtGui import QColor, QDesktopServices
from qgis.PyQt.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QFormLayout, QGroupBox,
                                 QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton, QSpinBox,
                                 QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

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
    "use_numpy": True, "rotation_tris": 12000,          # use_numpy: all the optional libraries (the older name)
    "lib_numpy": True, "lib_scipy": True, "lib_shapely": True,
    "msg_duration": 8, "show_success": True, "error_dialogs": True,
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


# short texts: the whole table must fit in the side panel
LIBRARY_STATES = {"used": ("In use", "#2e9d4f"), "off": ("Switched off", "#e08a00"),
                  "needs_numpy": ("Needs NumPy", "#e08a00"), "missing": ("Not installed", "#8a8a8a"),
                  "unused": ("Not used yet", "#8a8a8a")}
LIBRARY_HEADERS = ("Library", "Version", "Status", "Used for")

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
            self.msg("HELP.md could not be opened automatically - open it from: %s" % HELP_PATH, "Warning",
                     dialog=True)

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
        self.set_rot = QSpinBox()
        self.set_rot.setRange(1000, 100000)
        self.set_rot.setSingleStep(1000)
        self.set_rot.setToolTip("Maximum number of triangles drawn while the 3D view is being rotated (fewer = smoother, coarser)")
        self.set_rot.valueChanged.connect(self._on_rotation_tris)
        f.addRow("Max triangles while rotating", self.set_rot)
        outer.addWidget(perf)
        outer.addWidget(self._build_library_box())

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
        self.set_dialogs = QCheckBox("Show errors in a window")
        self.set_dialogs.setToolTip("An action that fails also opens a message window")
        self.set_dialogs.toggled.connect(self._on_error_dialogs)
        f.addRow(self.set_dialogs)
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
        return page          # lives in the side panel, which already scrolls

    def _build_library_box(self):
        """Table of the optional libraries: version, state and a check box for every one that the plugin uses."""
        box = QGroupBox("Optional acceleration libraries")
        # the table can be redrawn (a language switch) before the settings are loaded
        self._library_on = {key: True for key, lib in accel.LIBRARIES.items() if lib[1]}
        v = QVBoxLayout(box)
        self.np_check = QCheckBox("Switch off all libraries")
        self.np_check.setToolTip("One switch for all of them; the plugin then runs in pure Python.")
        self.np_check.toggled.connect(self._on_libraries_master)
        v.addWidget(self.np_check)
        self.lib_table = QTableWidget(len(accel.LIBRARIES), len(LIBRARY_HEADERS))
        self.lib_table.verticalHeader().setVisible(False)
        self.lib_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.lib_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        header = self.lib_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setStretchLastSection(True)
        self.lib_table.setMinimumHeight(200)
        self.lib_table.itemChanged.connect(self._on_library_item)
        v.addWidget(self.lib_table)
        self.lib_running = mark_dynamic(QLabel(""))
        self.lib_running.setWordWrap(True)
        v.addWidget(self.lib_running)
        note = QLabel("None of them is required: without a library the plugin uses its own pure Python code. Untick a "
                      "library in the table to switch off only that one. SciPy works only together with NumPy.")
        note.setWordWrap(True)
        v.addWidget(note)
        refresh = QPushButton("Refresh")
        refresh.setToolTip("Looks for the libraries again")
        refresh.clicked.connect(lambda checked=False: self.on_refresh_libraries())
        v.addWidget(refresh)
        return box

    def _libs_refresh(self):
        """Fills the table with the current state (and the active language)."""
        self.lib_table.blockSignals(True)
        self.lib_table.setHorizontalHeaderLabels([tr(h) for h in LIBRARY_HEADERS])
        for row, (key, name, version, state, purpose) in enumerate(accel.library_status()):
            label, color = LIBRARY_STATES[state]
            for col, text in enumerate((name, version, tr(label), tr(purpose))):
                item = QTableWidgetItem(text)
                item.setFlags(Qt.ItemFlag.ItemIsEnabled)
                item.setToolTip(text)
                if col == 0 and accel.LIBRARIES[key][1] is not None:
                    item.setData(Qt.ItemDataRole.UserRole, key)
                    if state != "missing":
                        # ticked only when really in use; greyed when it cannot be switched on here
                        fixed = state == "needs_numpy" or self.np_check.isChecked()
                        item.setFlags(Qt.ItemFlag.NoItemFlags if fixed
                                      else Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
                        item.setCheckState(Qt.CheckState.Checked if state == "used" else Qt.CheckState.Unchecked)
                if col == 2:
                    item.setForeground(QColor(color))
                self.lib_table.setItem(row, col, item)
        self.lib_table.blockSignals(False)
        self._libs_fit()
        self.lib_running.setText(tr_msg("Running in: %s" % tr(accel.engine_name())))

    def _libs_fit(self):
        """The table asks for the width of its columns, so that the side panel can show all of them."""
        self.lib_table.resizeColumnsToContents()
        widths = [self.lib_table.columnWidth(c) for c in range(3)]
        if all(isinstance(w, int) for w in widths):
            self.lib_table.setMinimumWidth(min(sum(widths) + 100, 420))
            rows = self.lib_table.verticalHeader().length() + self.lib_table.horizontalHeader().height()
            self.lib_table.setMinimumHeight(rows + 22)

    def _on_library_item(self, item):
        key = item.data(Qt.ItemDataRole.UserRole)
        if item.column() != 0 or key not in self._library_on:
            return
        on = item.checkState() == Qt.CheckState.Checked
        self._library_on[key] = on
        accel.set_library_enabled(key, on)
        self._store("lib_" + key, on)
        self._libraries_changed()

    def _on_error_dialogs(self, on):
        self.error_dialogs = bool(on)
        self._store("error_dialogs", on)

    def _on_libraries_master(self, off):
        accel.set_enabled(not off)
        self._store("use_numpy", not off)
        self._libraries_changed()

    def _libraries_changed(self):
        if not getattr(self, "_loading_settings", False):
            self._libs_refresh()
            self.viewer._invalidate()           # the 3D image depends on NumPy

    @guard
    def on_refresh_libraries(self):
        accel.refresh()
        self._libs_refresh()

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
            self.np_check.setChecked(not self._setting("use_numpy"))
            accel.set_enabled(bool(self._setting("use_numpy")))
            self._library_on = {key: self._setting("lib_" + key) for key, lib in accel.LIBRARIES.items() if lib[1]}
            for key, on in self._library_on.items():
                accel.set_library_enabled(key, on)
            self.set_rot.setValue(max(1000, min(100000, self._setting("rotation_tris"))))
            self.set_dur.setValue(max(1, min(60, self._setting("msg_duration"))))
            self.set_success.setChecked(self._setting("show_success"))
            self.set_dialogs.setChecked(self._setting("error_dialogs"))
            if self.set_remember_dir.isChecked():
                self._last_dir = self._setting("last_dir")
            accel.set_enabled(not self.np_check.isChecked())
            self.viewer.fast_max_tris = self.set_rot.value()
            self.msg_duration = self.set_dur.value()
            self.show_success = self.set_success.isChecked()
            self.error_dialogs = self.set_dialogs.isChecked()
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
