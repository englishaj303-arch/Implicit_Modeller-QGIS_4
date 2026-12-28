"""Opening data files as QGIS layers: delimited text, Excel / OpenDocument sheets, GeoJSON, GeoPackage, Shapefile,
DBF, DEM rasters and point clouds. Everything goes through QGIS's own providers (no extra dependencies)."""
import hashlib
import os
import tempfile
from pathlib import Path

from qgis.core import Qgis, QgsMessageLog, QgsPointCloudLayer, QgsProject, QgsRasterLayer, QgsVectorLayer
from qgis.PyQt.QtWidgets import QInputDialog

from ..core import spreadsheet, tableio
from ..core.i18n import tr, tr_msg
from . import qgis_compat
from .common import UserError

TEXT_EXT = {".csv", ".tsv", ".txt", ".dat", ".xyz", ".pts"}
SHEET_EXT = {".xlsx", ".xlsm", ".xls", ".ods"}
RASTER_EXT = {".tif", ".tiff", ".asc", ".img", ".vrt", ".dem", ".hgt", ".grd", ".nc", ".bil"}
POINTCLOUD_EXT = {".las", ".laz"}
SUBLAYER_SEPARATOR = "!!::!!"

_TABLES = "*.csv *.tsv *.txt *.dat *.xlsx *.xlsm *.xls *.ods *.json *.geojson *.gpkg *.shp *.dbf *.sqlite"
_RASTERS = "*.tif *.tiff *.asc *.img *.vrt *.dem *.hgt *.grd *.nc *.bil"


HELP = {
    "table": "Tables / drillhole data / points: CSV, TSV, TXT, DAT, XYZ, Excel (.xlsx, .xlsm, .xls), "
             "OpenDocument (.ods), GeoJSON, GeoPackage, Shapefile, DBF, SQLite (including layers without geometry).",
    "topo": "Topography: DEM rasters (GeoTIFF, ASC, IMG), LAS/LAZ point clouds (the layer index must be finished; "
            "the number of points is limited), point layers or tables (X/Y/Z fields or geometry).",
    "mesh": "Wireframes / surfaces: DXF (ASCII), OBJ, STL (ASCII and binary), PLY (ASCII and binary).",
}


def format_help(kind="all"):
    """What the plugin can open (shown in the Data card and in tooltips). kind: table, topo, mesh or all."""
    keys = ("table", "topo", "mesh") if kind == "all" else (kind,)
    return "\n".join(tr(HELP[k]) for k in keys)


def _groups():
    return [tr("CSV / text") + " (*.csv *.tsv *.txt *.dat *.xyz *.pts)",
            tr("Excel / OpenDocument") + " (*.xlsx *.xlsm *.xls *.ods)",
            tr("GeoJSON / JSON") + " (*.geojson *.json)",
            tr("GeoPackage / Shapefile / DBF / SQLite") + " (*.gpkg *.shp *.dbf *.sqlite)"]


def table_filter():
    """File dialog filter for data tables (group names in the active language)."""
    return ";;".join([tr("Data tables") + " (%s)" % _TABLES] + _groups() + [tr("All files") + " (*)"])


def multi_filter():
    """File dialog filter for opening several files at once (tables, DEM rasters, point clouds)."""
    return ";;".join([tr("All supported data files") + " (%s *.las *.laz *.xyz %s)" % (_RASTERS, _TABLES),
                      tr("All files") + " (*)"])


def topo_filter():
    """File dialog filter for topography sources (DEM rasters, point clouds and tables)."""
    return ";;".join([tr("Topography sources") + " (%s *.las *.laz *.xyz %s)" % (_RASTERS, _TABLES),
                      tr("DEM rasters") + " (%s)" % _RASTERS, tr("Point clouds") + " (*.las *.laz)"]
                     + _groups() + [tr("All files") + " (*)"])


def _norm(text):
    return text.replace("\\", "/").lower()


def find_loaded_layer(path):
    """A layer of the project that already uses this file (so it is not loaded twice), or None."""
    try:
        variants = {_norm(os.path.abspath(path)), _norm(Path(path).resolve().as_uri())}
    except (OSError, ValueError):                 # an unreachable network path, an odd file name
        variants = {_norm(os.path.abspath(path))}
    for lyr in QgsProject.instance().mapLayers().values():
        src = _norm(lyr.source())
        if "layername=" in src:
            continue
        # compare the whole path (the part before '|' / '?'), not a substring: data.csv is not data.csv_backup
        if src.split("|", 1)[0].split("?", 1)[0] in variants:
            return lyr
    return None


def _checked(layer, what, path):
    if layer is None or not layer.isValid():
        hint = ""
        if os.path.splitext(path)[1].lower() == ".xls":
            hint = tr(" The old .xls format may not be supported by this GDAL build - save the sheet as .xlsx or .csv.")
        raise UserError(tr("Could not open %s: %s.%s") % (tr(what), os.path.basename(path), hint))
    return layer


_temp = None                      # the folder of the CSV copies of sheets that GDAL cannot read (removed at unload)
FALLBACK_DRIVERS = {".xls": "XLS", ".ods": "ODS"}


def cleanup_temp_files():
    """Removes the temporary CSV copies (called when the plugin is unloaded)."""
    global _temp
    if _temp is not None:
        _temp.cleanup()
        _temp = None


def _temp_dir():
    global _temp
    if _temp is None:
        _temp = tempfile.TemporaryDirectory(prefix="implicit_modeller_")
    return _temp.name


def _open_sheet_without_gdal(path, ext, parent):
    """.ods in pure Python, .xls through xlrd: the chosen sheet becomes a temporary CSV file read as a text table.
    Used when this GDAL has no ODS / XLS driver (the XLS driver is often missing)."""
    base = os.path.basename(path)
    try:
        sheets = spreadsheet.read_ods(path) if ext == ".ods" else spreadsheet.read_xls(path)
    except spreadsheet.SpreadsheetError as exc:
        raise UserError(tr_msg(str(exc))) from exc
    names = [n for n, rows in sheets.items() if rows]
    if not names:
        raise UserError(tr("The file has no data: %s") % base)
    sheet = names[0]
    if len(names) > 1:
        sheet, ok = QInputDialog.getItem(parent, tr("Select sheet"), tr("Sheet / layer in %s:") % base, names, 0, False)
        if not ok:
            return None
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in "%s__%s" % (os.path.splitext(base)[0], sheet))
    # the full path and the exact sheet name make the file unique: equal names in two folders must not overwrite
    digest = hashlib.sha256(("%s\0%s" % (path, sheet)).encode("utf-8", "surrogatepass")).hexdigest()[:12]
    csv_path = spreadsheet.write_csv(sheets[sheet], os.path.join(_temp_dir(), "%s_%s.csv" % (safe[:96], digest)))
    QgsMessageLog.logMessage("%s was read without GDAL (sheet %s, temporary copy %s)" % (base, sheet, csv_path),
                             "Implicit Modeller", Qgis.MessageLevel.Info)
    return _checked(QgsVectorLayer(tableio.delimited_uri(csv_path), "%s - %s" % (base, sheet), "delimitedtext"),
                    "the sheet", path)


def _open_table(path, parent):
    ext = os.path.splitext(path)[1].lower()
    base = os.path.basename(path)
    if ext in TEXT_EXT:
        return _checked(QgsVectorLayer(tableio.delimited_uri(path), base, "delimitedtext"), "the text table", path)
    driver = FALLBACK_DRIVERS.get(ext)
    if driver is not None and qgis_compat.ogr_driver_available(driver) is False:
        return _open_sheet_without_gdal(path, ext, parent)                 # this GDAL cannot read the format at all
    try:
        return _open_with_ogr(path, ext, base, parent)
    except UserError:
        if driver is None:
            raise
        return _open_sheet_without_gdal(path, ext, parent)                 # GDAL has the driver but failed: try ours


def _open_with_ogr(path, ext, base, parent):
    probe = _checked(QgsVectorLayer(path, base, "ogr"), "the data file", path)
    sheets = [parts[1] for parts in (s.split(SUBLAYER_SEPARATOR) for s in probe.dataProvider().subLayers())
              if len(parts) > 1]
    options = "|option:HEADERS=FORCE" if ext in SHEET_EXT else ""       # the first row is the header
    if len(sheets) > 1:
        sheet, ok = QInputDialog.getItem(parent, tr("Select sheet"), tr("Sheet / layer in %s:") % base, sheets, 0, False)
        if not ok:
            return None
        if any(ch in sheet for ch in '|"\'\n\r'):
            raise UserError(tr("The sheet name contains a character that cannot be used (| or quotes) - rename the sheet."))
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
        loaded = find_loaded_layer(path)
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
