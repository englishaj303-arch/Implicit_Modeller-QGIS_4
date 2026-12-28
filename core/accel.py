"""Optional acceleration libraries (they ship with most QGIS installations, but none of them is ever required).

Rule: every function has a pure-Python path. A library is used only when
  * it can be imported (and is new enough), and
  * it has not been disabled by the user (all of them: set_enabled, one of them: set_library_enabled), and
  * its code path does not raise (otherwise the computation is repeated in pure Python).
"""
import importlib
from importlib import metadata
from importlib import util as importutil

try:
    import numpy as _np
except Exception:  # noqa: BLE001 - missing or broken NumPy = use pure Python
    _np = None

# key: (name, module to import (None = the plugin does not use it yet), what it is used for)
LIBRARIES = {
    "numpy": ("NumPy", "numpy", "faster geometry: RBF model, isosurfaces, Z-buffer image, variogram, kriging"),
    "scipy": ("SciPy", "scipy.spatial", "cKDTree: search of the nearest points for the topography surface (needs NumPy)"),
    "shapely": ("Shapely", "shapely", "repair of invalid body polygons in the QGIS section layers; version 2 or newer"),
    "pandas": ("pandas", None, "not used yet (reserved for tables)"),
    "matplotlib": ("Matplotlib", None, "not used yet (reserved for charts)"),
}
MAX_LOG_NOTES = 200

_enabled = True
_disabled = set()
_loaded = {}            # key -> module or None (SciPy and Shapely are imported on first use)
_log = []


def _load(key):
    if key not in _loaded:
        try:
            module = importlib.import_module(LIBRARIES[key][1])
            if key == "shapely" and int(importlib.import_module("shapely").__version__.split(".")[0]) < 2:
                module = None
        except Exception:  # noqa: BLE001 - missing or broken library = pure Python
            module = None
        _loaded[key] = module
    return _loaded[key]


def refresh():
    """Forgets the earlier import results (a library may have been installed since)."""
    _loaded.clear()
    importlib.invalidate_caches()


def numpy_available():
    return _np is not None


def set_enabled(flag):
    global _enabled
    _enabled = bool(flag)


def set_library_enabled(key, flag):
    if flag:
        _disabled.discard(key)
    else:
        _disabled.add(key)


def _allowed(key):
    return _enabled and key not in _disabled


def np_or_none():
    """The numpy module if it should be used, otherwise None."""
    return _np if (_np is not None and _allowed("numpy")) else None


def kdtree_or_none():
    """scipy.spatial.cKDTree if SciPy should be used (it works on NumPy arrays), otherwise None."""
    if np_or_none() is None or not _allowed("scipy"):
        return None
    module = _load("scipy")
    return None if module is None else module.cKDTree


def shapely_or_none():
    return _load("shapely") if _allowed("shapely") else None


def _version(key):
    try:
        return metadata.version(key)
    except Exception:  # noqa: BLE001 - no package metadata (some bundled installs)
        module = _loaded.get(key) if key != "numpy" else _np
        return str(getattr(module, "__version__", "?"))


def library_status():
    """[(key, name, version, state, purpose)]; state: 'used', 'off', 'needs_numpy', 'missing' or 'unused'
    (installed, but the plugin does not use it yet). Unused libraries are only looked up, not imported."""
    rows = []
    for key, (name, module, purpose) in LIBRARIES.items():
        if module is None:
            state = "unused" if importutil.find_spec(key) is not None else "missing"
        elif not (numpy_available() if key == "numpy" else _load(key)):
            state = "missing"
        elif not _allowed(key):
            state = "off"
        elif key == "scipy" and np_or_none() is None:
            state = "needs_numpy"
        else:
            state = "used"
        rows.append((key, name, "-" if state == "missing" else _version(key), state, purpose))
    return rows


def engine_name():
    used = ["%s %s" % (name, version) for _key, name, version, state, _p in library_status() if state == "used"]
    return " + ".join(used) if used else "pure Python"


def note_fallback(where, exc, library="NumPy"):
    """Records that a library path failed and the fallback ran (read by the GUI for the log)."""
    _log.append("%s: %s failed (%s) - pure Python used" % (where, library, exc))
    del _log[:-MAX_LOG_NOTES]


def pop_notes():
    out = list(_log)
    del _log[:]
    return out
