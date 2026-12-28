"""The places where the plugin depends on the native QGIS API, gathered and made defensive.

QGIS changes these APIs between versions (scoped enums in Qt6, new classes), and some builds lack features (a GDAL
without the XLS driver, a point cloud layer that is not indexed yet). Every function here checks what it needs, turns a
missing piece into a clear message and accepts a replacement for the QGIS class (`..._cls=`) so that the logic can be
tested without QGIS."""
import math

from ..core.i18n import tr_msg


class QgisApiError(Exception):
    """A QGIS feature is missing or failed; the message is meant for the user."""


def enum_member(cls, scoped, name):
    """cls.<scoped>.<name> (Qt6 / QGIS 4) or cls.<name> (older flat enums); None when neither exists."""
    holder = getattr(cls, scoped, None)
    if holder is not None and hasattr(holder, name):
        return getattr(holder, name)
    return getattr(cls, name, None)


# ---------------------------------------------------------------- point clouds
def pointcloud_not_ready(layer):
    """None when the point cloud layer can be exported, else the reason (invalid layer, index not built yet)."""
    if layer is None or not layer.isValid():
        return "The point cloud layer is not valid (check the file and the point cloud provider)."
    provider = layer.dataProvider() if hasattr(layer, "dataProvider") else None
    if provider is None:
        return "The point cloud layer has no data provider."
    index = provider.index() if hasattr(provider, "index") else None
    if index is not None and hasattr(index, "isValid") and not index.isValid():
        return ("The point cloud is not indexed yet - wait until the indexing finishes (icon in the lower right "
                "corner of QGIS), or convert it to a DEM.")
    count = provider.pointCount() if hasattr(provider, "pointCount") else -1
    if count == 0:
        return "The point cloud contains no points."
    return None


def prepare_pointcloud_export(layer, max_points, exporter_cls=None):
    """Creates and prepares the exporter (call it in the main thread). Raises QgisApiError with a clear message."""
    reason = pointcloud_not_ready(layer)
    if reason:
        raise QgisApiError(reason)
    if exporter_cls is None:
        try:
            from qgis.core import QgsPointCloudLayerExporter as exporter_cls
        except ImportError as exc:
            raise QgisApiError("This QGIS has no QgsPointCloudLayerExporter (QGIS 3.28 or newer is needed) - convert "
                               "the point cloud to a DEM with Processing and use the raster.") from exc
    try:
        exporter = exporter_cls(layer)
        fmt = enum_member(exporter_cls, "ExportFormat", "Memory")
        if fmt is None:
            raise QgisApiError("The point cloud exporter has no memory layer output in this QGIS version.")
        exporter.setFormat(fmt)
        if callable(getattr(exporter, "setAttributes", None)):
            exporter.setAttributes([])                     # only the geometry is needed
        exporter.setPointsLimit(int(max_points))
        exporter.prepareExport()
    except QgisApiError:
        raise
    except Exception as exc:  # noqa: BLE001 - the exporter API differs between QGIS versions
        raise QgisApiError("The point cloud export could not be prepared: %s" % exc) from exc
    return exporter


def run_pointcloud_export(exporter, feedback=None):
    """The export itself: fills the memory layer the exporter created in prepare_pointcloud_export. This is the slow
    part and may run in a background thread (QgsFeedback.cancel() stops it); take the layer afterwards in the main
    thread with take_pointcloud_layer."""
    try:
        try:
            exporter.doExport(feedback) if feedback is not None else exporter.doExport()
        except TypeError:
            exporter.doExport()                            # an older signature without the feedback
    except Exception as exc:  # noqa: BLE001 - the exporter API differs between QGIS versions
        raise QgisApiError("The point cloud export failed: %s" % exc) from exc


def take_pointcloud_layer(exporter):
    """The exported memory layer (main thread, after run_pointcloud_export)."""
    try:
        layer = exporter.takeExportedLayer()
    except Exception as exc:  # noqa: BLE001 - see above
        raise QgisApiError("The exported point cloud layer could not be taken: %s" % exc) from exc
    if layer is None:
        raise QgisApiError("The point cloud export gave no layer.")
    return layer


def layer_points(vlayer, transform=None):
    """[(x, y, z)] of an exported point layer; points without a finite Z are skipped, XY go through transform(x, y)
    (returning None drops the point). Returns (points, skipped)."""
    pts, skipped = [], 0
    for feat in vlayer.getFeatures():
        geom = feat.geometry()
        if geom is None or geom.isNull():
            skipped += 1
            continue
        pt = geom.constGet() if hasattr(geom, "constGet") else None
        if pt is None or not hasattr(pt, "x"):
            vertices = list(geom.vertices())
            pt = vertices[0] if vertices else None
        if pt is None or not pt.is3D() or not math.isfinite(pt.z()) or not (math.isfinite(pt.x()) and math.isfinite(pt.y())):
            skipped += 1
            continue
        x, y = pt.x(), pt.y()
        if transform is not None:
            res = transform(x, y)
            if res is None:
                skipped += 1
                continue
            x, y = res
        pts.append((x, y, pt.z()))
    return pts, skipped


# ---------------------------------------------------------------- GDAL drivers
def ogr_driver_available(name, ogr_module=None):
    """True / False when GDAL / OGR is known to have (not have) the vector driver `name`; None when this cannot be told."""
    if ogr_module is None:
        try:
            from osgeo import ogr as ogr_module
        except ImportError:
            return None
    try:
        return ogr_module.GetDriverByName(name) is not None
    except Exception:  # noqa: BLE001 - a broken GDAL binding: unknown
        return None


# ---------------------------------------------------------------- rasters in another CRS
def reverse_xy(fn):
    """fn(x, y) of make_xy_transform -> the inverse function (project CRS -> the CRS of the layer), None for a failure."""
    tr = fn.transform
    from qgis.core import Qgis, QgsPointXY
    direction = enum_member(Qgis, "TransformDirection", "Reverse")
    if direction is None:
        from qgis.core import QgsCoordinateTransform
        direction = QgsCoordinateTransform.TransformDirection.ReverseTransform

    def back(x, y):
        try:
            p = tr.transform(QgsPointXY(x, y), direction)
        except Exception:  # noqa: BLE001 - QgsCsException
            return None
        return (p.x(), p.y()) if math.isfinite(p.x()) and math.isfinite(p.y()) else None

    return back


def raster_sampler(layer):
    """sample(x, y) -> the value of band 1 at a point in the layer's CRS, None outside or at no data."""
    from qgis.core import QgsPointXY
    provider = layer.dataProvider()
    if provider is None or not hasattr(provider, "sample"):
        raise QgisApiError("This QGIS cannot sample the raster (QgsRasterDataProvider.sample is missing).")
    ext = layer.extent()

    def sample(x, y):
        if not (ext.xMinimum() <= x <= ext.xMaximum() and ext.yMinimum() <= y <= ext.yMaximum()):
            return None
        value, ok = provider.sample(QgsPointXY(x, y), 1)
        return value if ok and math.isfinite(value) else None

    return sample


# ---------------------------------------------------------------- coordinate systems
def make_xy_transform(src_crs, dst_crs, context, transform_cls=None, point_cls=None):
    """fn(x, y) -> (x, y) in dst_crs or None, built on QgsCoordinateTransform; None when no transformation is needed
    (the same or an invalid CRS). Raises QgisApiError when QGIS cannot transform between the two."""
    if not (src_crs.isValid() and dst_crs.isValid()) or src_crs == dst_crs:
        return None
    if transform_cls is None or point_cls is None:
        from qgis.core import QgsCoordinateTransform, QgsPointXY
        transform_cls, point_cls = transform_cls or QgsCoordinateTransform, point_cls or QgsPointXY
    tr = transform_cls(src_crs, dst_crs, context)
    if not tr.isValid():
        raise QgisApiError(tr_msg("QGIS cannot transform between %s and %s." % (src_crs.authid(), dst_crs.authid())))

    def fn(x, y):
        try:
            p = tr.transform(point_cls(x, y))
        except Exception:  # noqa: BLE001 - QgsCsException (a point outside the validity of the projection)
            return None
        return (p.x(), p.y()) if math.isfinite(p.x()) and math.isfinite(p.y()) else None

    fn.transform = tr
    return fn
