"""Compatibility tool factory; definitions are discovered from the plugin package."""
def business_tools(repository, context):
    from retailq.tools.catalog import ToolCatalog, scan_builtin_plugins
    catalog = ToolCatalog()
    scan_builtin_plugins(catalog)
    return [entry.bind(repository, context) for entry in catalog.snapshot().definitions]
