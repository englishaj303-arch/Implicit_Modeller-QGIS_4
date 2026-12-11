"""Runs long computations in the background via QgsTask (QGIS stays usable)."""
import traceback

from qgis.core import QgsTask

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

    def _progress(self, frac):
        self.setProgress(max(0.0, min(1.0, frac)) * 100.0)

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
        if self.isCanceled() and self._error is None:
            if self._cancel_cb:
                self._cancel_cb()
        elif result:
            self._ok(self._result)
        elif self._error is not None:
            self._err(*self._error)
        else:
            self._err(RuntimeError("Task failed without details"), "")
