"""Volitelné zrychlení přes NumPy (v QGIS je NumPy dodáváno, ale nikdy se nevyžaduje).

Pravidlo: každá funkce má čistě pythonovou cestu. NumPy se použije jen když
  * jde naimportovat, a
  * není vypnuté uživatelem (set_enabled(False)), a
  * numerická cesta nevyhodí výjimku (pak se výpočet zopakuje v čistém Pythonu).
"""
try:
    import numpy as _np
except Exception:  # noqa: BLE001 – chybějící i poškozený NumPy = použij čistý Python
    _np = None

_enabled = True
_log = []


def numpy_available():
    return _np is not None


def set_enabled(flag):
    global _enabled
    _enabled = bool(flag)


def np_or_none():
    """Modul numpy, pokud se má použít, jinak None."""
    return _np if (_np is not None and _enabled) else None


def engine_name():
    return "NumPy %s" % _np.__version__ if np_or_none() is not None else "čistý Python"


def note_fallback(where, exc):
    """Zaznamená, že numerická cesta selhala a běží záloha (čte GUI pro log)."""
    _log.append("%s: NumPy selhalo (%s) – použit čistý Python" % (where, exc))


def pop_notes():
    out = list(_log)
    del _log[:]
    return out
