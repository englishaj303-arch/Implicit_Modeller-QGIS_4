"""Opening data files as QGIS layers: delimited text, Excel / OpenDocument sheets, GeoJSON, GeoPackage, Shapefile,
DBF, DEM rasters and point clouds. Everything goes through QGIS's own providers (no extra dependencies)."""
import os
from pathlib import Path

from qgis.core import QgsPointCloudLayer, QgsProject, QgsRasterLayer, QgsVectorLayer
from qgis.PyQt.QtWidgets import QInputDialog

from ..core import tableio
from ..core.i18n import tr
from .common import UserError

TEXT_EXT = {".csv", ".tsv", ".txt", ".dat", ".xyz", ".pts"}
SHEET_EXT = {".xlsx", ".xlsm", ".xls", ".ods"}
RASTER_EXT = {".tif", ".tiff", ".asc", ".img", ".vrt", ".dem", ".hgt", ".grd", ".nc", ".bil"}
POINTCLOUD_EXT = {".las", ".laz"}
SUBLAYER_SEPARATOR = "!!::!!"

_TABLES = "*.csv *.tsv *.txt *.dat *.xlsx *.xlsm *.xls *.ods *.json *.geojson *.gpkg *.shp *.dbf *.sqlite"
_RASTERS = "*.tif *.tiff *.asc *.img *.vrt *.dem *.hgt *.grd *.nc *.bil"


def _groups():
    return [tr("CSV / text") + " (*.csv *.tsv *.txt *.dat *.xyz *.pts)",
            tr("Excel / OpenDocument") + " (*.xlsx *.xlsm *.xls *.ods)",
            tr("GeoJSON / JSON") + " (*.geojson *.json)",
            tr("GeoPackage / Shapefile / DBF / SQLite") + " (*.gpkg *.shp *.dbf *.sqlite)"]


def table_filter():
    """File dialog filter for data tables (group names in the active language)."""
    return ";;".join([tr("Data tables") + " (%s)" % _TABLES] + _groups() + [tr("All files") + " (*)"])


def topo_filter():
    """File dialog filter for topography sources (DEM rasters, point clouds and tables)."""
    return ";;".join([tr("Topography sources") + " (%s *.las *.laz *.xyz %s)" % (_RASTERS, _TABLES),
                      tr("DEM rasters") + " (%s)" % _RASTERS, tr("Point clouds") + " (*.las *.laz)"]
                     + _groups() + [tr("All files") + " (*)"])


def _norm(text):
    return text.replace("\\", "/").lower()


def _find_loaded(path):
    """A layer of the project that already uses this file (so it is not loaded twice), or None."""
    variants = {_norm(os.path.abspath(path)), _norm(Path(path).resolve().as_uri())}
    for lyr in QgsProject.instance().mapLayers().values():
        src = _norm(lyr.source())
        if any(v in src for v in variants) and "layername=" not in src:
            return lyr
    return None


def _checked(layer, what, path):
    if layer is None or not layer.isValid():
        hint = ""
        if os.path.splitext(path)[1].lower() == ".xls":
            hint = tr(" The old .xls format may not be supported by this GDAL build - save the sheet as .xlsx or .csv.")
        raise UserError(tr("Could not open %s: %s.%s") % (tr(what), os.path.basename(path), hint))
    return layer


def _open_table(path, parent):
    ext = os.path.splitext(path)[1].lower()
    base = os.path.basename(path)
    if ext in TEXT_EXT:
        return _checked(QgsVectorLayer(tableio.delimited_uri(path), base, "delimitedtext"), "the text table", path)
    probe = _checked(QgsVectorLayer(path, base, "ogr"), "the data file", path)
    sheets = [parts[1] for parts in (s.split(SUBLAYER_SEPARATOR) for s in probe.dataProvider().subLayers())
              if len(parts) > 1]
    options = "|option:HEADERS=FORCE" if ext in SHEET_EXT else ""       # the first row is the header
    if len(sheets) > 1:
        sheet, ok = QInputDialog.getItem(parent, tr("Select sheet"), tr("Sheet / layer in %s:") % base, sheets, 0, False)
        if not ok:
            return None
        return _checked(QgsVectorLayer("%s|layername=%s%s" % (path, sheet, options), "%s - %s" % (base, sheet), "ogr"),
                        "the sheet", path)
    if options:
        return _checked(QgsVectorLayer(path + options, base, "ogr"), "the sheet", path)
    return probe


def open_file_as_layer(path, kind, parent=None):
    """Opens a file as a QGIS layer and adds it to the project. kind: 'table' or 'topo'.
    Returns the layer, or None when the user cancelled the sheet selection."""
    path = os.path.abspath(path)
    if not os.path.isfile(path):
        raise UserError(tr("The file does not exist: %s") % path)
    low = _norm(path)
    ext = os.path.splitext(low)[1]
    if ext not in SHEET_EXT:
        loaded = _find_loaded(path)
        if loaded is not None:
            return loaded
    base = os.path.basename(path)
    layer = None
    if kind == "topo" and ext in RASTER_EXT:
        layer = _checked(QgsRasterLayer(path, base), "the DEM raster", path)
    elif kind == "topo" and ext in POINTCLOUD_EXT:
        provider = "copc" if low.endswith(".copc.laz") else "pdal"
        layer = _checked(QgsPointCloudLayer(path, base, provider), "the point cloud", path)
    elif kind == "table" and ext in RASTER_EXT | POINTCLOUD_EXT:
        raise UserError(tr("%s is a raster / point cloud. Use it as the Topography source instead of a table.") % base)
    else:
        layer = _open_table(path, parent)
    if layer is not None:
        QgsProject.instance().addMapLayer(layer)
    return layer
