"""Plugin entry point: menu/toolbar action and the stand-alone window."""
import contextlib
import os

from qgis.PyQt.QtGui import QAction, QIcon  # Qt6 / QGIS 4

MENU = "&Implicit Modeller"


class ImplicitModellerPlugin:
    def __init__(self, iface):
        self.iface = iface
        self.action = None
        self.window = None

    def initGui(self):
        icon = QIcon(os.path.join(os.path.dirname(__file__), "icon.svg"))
        self.action = QAction(icon, "Implicit Modeller", self.iface.mainWindow())
        self.action.setCheckable(True)
        self.action.toggled.connect(self._toggle)
        self.iface.addPluginToMenu(MENU, self.action)
        self.iface.addToolBarIcon(self.action)

    def _ensure_window(self):
        if self.window is not None:
            try:
                self.window.isVisible()              # raises RuntimeError when Qt has deleted the window
            except RuntimeError:
                self.window = None
        if self.window is None:
            from .gui.window import ImplicitModellerWindow
            self.window = ImplicitModellerWindow(self.iface, self.iface.mainWindow())
            self.window.visibilityChanged.connect(self._sync)
        return self.window

    def _toggle(self, checked):
        win = self._ensure_window()
        if checked:
            win.show()
            win.raise_()
            win.activateWindow()
        else:
            win.hide()

    def _sync(self, visible):
        if self.action is not None and self.action.isChecked() != visible:
            self.action.blockSignals(True)
            self.action.setChecked(visible)
            self.action.blockSignals(False)

    def unload(self):
        if self.action is not None:
            self.iface.removePluginMenu(MENU, self.action)
            self.iface.removeToolBarIcon(self.action)
            self.action.deleteLater()
            self.action = None
        if self.window is not None:
            with contextlib.suppress(TypeError, RuntimeError):     # the signal may already be disconnected
                self.window.visibilityChanged.disconnect(self._sync)
            self.window.shutdown()               # cancels the running task and disconnects signals
            self.window.close()
            self.window.deleteLater()
            self.window = None
        with contextlib.suppress(ImportError):
            from .gui import file_loader
            file_loader.cleanup_temp_files()     # the CSV copies of sheets that were read without GDAL
