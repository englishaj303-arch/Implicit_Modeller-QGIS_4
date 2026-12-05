"""QGIS plugin entry: QGIS calls classFactory(iface) to create the plugin."""


def classFactory(iface):
    from .plugin import ImplicitModellerPlugin
    return ImplicitModellerPlugin(iface)
