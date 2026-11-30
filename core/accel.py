"""Optional NumPy acceleration (NumPy ships with QGIS, but it is never required).

Rule: every function has a pure-Python path. NumPy is used only when
  * it can be imported, and
  * it has not been disabled by the user (set_enabled(False)), and
  * the numeric path does not raise (otherwise the computation is repeated in pure Python).
"""
try:
    import numpy as _np
except Exception:  # noqa: BLE001 - missing or broken NumPy = use pure Python
    _np = None

_enabled = True
_log = []


def numpy_available():
    return _np is not None


def set_enabled(flag):
    global _enabled
    _enabled = bool(flag)


def np_or_none():
    """The numpy module if it should be used, otherwise None."""
    return _np if (_np is not None and _enabled) else None


def engine_name():
    return "NumPy %s" % _np.__version__ if np_or_none() is not None else "pure Python"


def note_fallback(where, exc):
    """Records that the numeric path failed and the fallback ran (read by the GUI for the log)."""
    _log.append("%s: NumPy failed (%s) - pure Python used" % (where, exc))


def pop_notes():
    out = list(_log)
    del _log[:]
    return out
