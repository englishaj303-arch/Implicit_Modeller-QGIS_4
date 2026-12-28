"""Helpers shared by the window and its panels: logging, user errors, the error guard decorator."""
import contextlib
import functools
import traceback

from qgis.core import Qgis, QgsMessageLog
from qgis.PyQt.QtWidgets import QDoubleSpinBox

from ..core.util import Cancelled

LOG_TAG = "Implicit Modeller"


def lvl(name):
    return getattr(Qgis.MessageLevel, name)


class UserError(Exception):
    """Input error the user should fix (shown in the message bar and in a dialog)."""


@contextlib.contextmanager
def file_errors():
    """Turns OSError (locked file, no permission, full disk) of a file write into a readable UserError."""
    try:
        yield
    except OSError as exc:
        raise UserError("The file cannot be written: %s" % exc) from exc


def call_guarded(win, fn, *a, **k):
    """Calls fn(*a, **k) and turns its exceptions into messages and an error dialog (returns None then). Used for button
    handlers (see guard) and for the callbacks of background tasks, whose exceptions would otherwise reach QGIS."""
    try:
        return fn(*a, **k)
    except UserError as e:
        win.msg(str(e), "Warning", dialog=True)
    except Cancelled:
        win.msg("Operation cancelled.", "Info")
    except Exception as e:  # noqa: BLE001
        QgsMessageLog.logMessage(traceback.format_exc(), LOG_TAG, lvl("Critical"))
        win.msg("Unexpected error: %s (details in Log Messages > Implicit Modeller)" % e, "Critical", dialog=True)
    return None


def guard(fn):
    """Turns exceptions raised in a button handler into messages and an error dialog."""
    @functools.wraps(fn)
    def wrapper(self, *a, **k):
        return call_guarded(self, fn, self, *a, **k)
    return wrapper


def make_spin(lo, hi, val, dec=3, step=1.0):
    s = QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setDecimals(dec)
    s.setSingleStep(step)
    s.setValue(val)
    return s
