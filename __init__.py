def classFactory(iface):
    from .plugin import ImplicitModellerPlugin
    return ImplicitModellerPlugin(iface)
