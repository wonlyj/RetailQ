"""Compatibility entry point: all execution delegates to the shared pipeline."""
from retailq.tools.contracts import ToolContext, ToolOutcome
from retailq.tools.engine import ToolEngine
from retailq.tools.results import error_payload


def failure(code, message, state='unrecorded'):
    return ToolOutcome(error_payload(code, message), state)


class ToolRegistry(ToolEngine):
    pass


def build_registry(repository, context, settings, *, snapshot=None, audit=None):
    from retailq.tools.catalog import ToolCatalog, scan_builtin_plugins
    if snapshot is None:
        catalog = ToolCatalog()
        scan_builtin_plugins(catalog)
        snapshot = catalog.snapshot()
    return ToolRegistry(settings, repository, context, snapshot=snapshot, audit=audit)
