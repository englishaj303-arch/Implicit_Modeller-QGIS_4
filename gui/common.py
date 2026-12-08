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
    """Input error the user should fix (shown in the message bar)."""


@contextlib.contextmanager
def file_errors():
    """Turns OSError (locked file, no permission, full disk) of a file write into a readable UserError."""
    try:
        yield
    except OSError as exc:
        raise UserError("The file cannot be written: %s" % exc) from exc


def guard(fn):
    """Turns exceptions raised in a button handler into message-bar messages."""
    @functools.wraps(fn)
    def wrapper(self, *a, **k):
        try:
            return fn(self, *a, **k)
        except UserError as e:
            self.msg(str(e), "Warning")
        except Cancelled:
            self.msg("Operation cancelled.", "Info")
        except Exception as e:  # noqa: BLE001
            QgsMessageLog.logMessage(traceback.format_exc(), LOG_TAG, lvl("Critical"))
            self.msg("Unexpected error: %s (details in Log Messages > Implicit Modeller)" % e, "Critical")
    return wrapper


def make_spin(lo, hi, val, dec=3, step=1.0):
    s = QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setDecimals(dec)
    s.setSingleStep(step)
    s.setValue(val)
    return s
