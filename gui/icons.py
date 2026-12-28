"""Loading of the plugin SVG icons (icons/ folder)."""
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
    "Validation": "validation",
    "Data": "data",
    "Settings": "settings",
}
_CACHE = {}


def icon(name):
    """QIcon by file name (without .svg); an empty icon when the file is missing."""
    if name not in _CACHE:
        path = os.path.join(_DIR, name + ".svg")
        _CACHE[name] = QIcon(path) if os.path.isfile(path) else QIcon()
    return _CACHE[name]


def icon_for_title(title):
    name = _BY_TITLE.get(title)
    return icon(name) if name else QIcon()
