"""Runs long computations in the background via QgsTask (QGIS stays usable)."""
import time
import traceback

from qgis.core import Qgis, QgsMessageLog, QgsTask

from ..core.util import Cancelled

_CAN_CANCEL = QgsTask.Flag.CanCancel      # scoped enum (QGIS 4 / Qt6)


class FuncTask(QgsTask):
    """func(progress(frac 0..1), cancelled()) -> result; callbacks run in the main thread."""

    def __init__(self, description, func, on_success, on_error, on_cancel=None):
        super().__init__(description, _CAN_CANCEL)
        self._func = func
        self._ok = on_success
        self._err = on_error
        self._cancel_cb = on_cancel
        self._result = None
        self._error = None
        self._last_report = 0.0

    def _progress(self, frac):
        """Called by the computation (in the worker thread): reports the progress at most ~10 times a second and gives
        the GIL to the QGIS interface thread, so a long pure Python calculation does not freeze QGIS."""
        now = time.monotonic()
        frac = max(0.0, min(1.0, frac)) if frac == frac else 0.0
        if frac >= 1.0 or now - self._last_report >= 0.1:
            self._last_report = now
            self.setProgress(frac * 100.0)
        time.sleep(0)

    def run(self):
        try:
            self._result = self._func(self._progress, self.isCanceled)
            return True
        except Exception as exc:  # noqa: BLE001 - we want to catch Cancelled as well
            if isinstance(exc, Cancelled):
                return False
            self._error = (exc, traceback.format_exc())
            return False

    def finished(self, result):
        """Runs in the main thread. Whatever a callback raises is logged, never passed on to QGIS."""
        try:
            if self.isCanceled() and self._error is None:
                if self._cancel_cb:
                    self._cancel_cb()
            elif result:
                self._ok(self._result)
            elif self._error is not None:
                self._err(*self._error)
            else:
                self._err(RuntimeError("Task failed without details"), "")
        except Exception:  # noqa: BLE001 - the last line of defence of the task callbacks
            QgsMessageLog.logMessage(traceback.format_exc(), "Implicit Modeller", Qgis.MessageLevel.Critical)
