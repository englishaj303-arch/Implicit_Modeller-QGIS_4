"""Načítání SVG ikon pluginu (složka icons/)."""
import os

from qgis.PyQt.QtGui import QIcon

_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "icons")
_BY_TITLE = {
    "Topography": "topography",
    "Drillholes": "drillholes",
    "Wireframing": "wireframing",
    "Geological Models": "geological_models",
    "Block Models": "block_models",
    "Charts": "charts",
}
_CACHE = {}


def icon(name):
    """QIcon podle názvu souboru (bez .svg); prázdná ikona, když soubor chybí."""
    if name not in _CACHE:
        path = os.path.join(_DIR, name + ".svg")
        _CACHE[name] = QIcon(path) if os.path.isfile(path) else QIcon()
    return _CACHE[name]


def icon_for_title(title):
    name = _BY_TITLE.get(title)
    return icon(name) if name else QIcon()
