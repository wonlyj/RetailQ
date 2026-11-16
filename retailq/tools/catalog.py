"""Trusted in-process registration and stable request snapshots."""
from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
import importlib
import json
import pkgutil
from threading import RLock

from retailq.tools.contracts import ToolDefinition, ToolSnapshot
from retailq.tools.validation import check_schema


def schema_fingerprint(definition: ToolDefinition) -> str:
    value = {'key': asdict(definition.key), 'description': definition.description,
             'schema': definition.input_schema, 'policy': asdict(definition.policy)}
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()).hexdigest()


class ToolCatalog:
    def __init__(self):
        self._definitions = {}
        self._lock = RLock()

    def register(self, definition: ToolDefinition) -> None:
        if (not definition.key.name or len(definition.key.name) > 128 or not definition.description.strip()
                or definition.key.source not in ('builtin', 'mcp')
                or (definition.key.source == 'mcp') != bool(definition.key.server)
                or definition.policy.access not in ('read', 'write', 'deny')):
            raise ValueError('invalid tool definition')
        check_schema(definition.input_schema)
        with self._lock:
            if definition.key.name in self._definitions:
                raise ValueError('duplicate tool name')
            self._definitions[definition.key.name] = deepcopy(definition)

    def snapshot(self) -> ToolSnapshot:
        with self._lock:
            entries = tuple(deepcopy(tuple(self._definitions.values())))
        fingerprint = sha256(''.join(schema_fingerprint(d) for d in entries).encode()).hexdigest()
        return ToolSnapshot(entries, fingerprint)


def scan_builtin_plugins(catalog: ToolCatalog) -> None:
    from retailq.tools import plugins
    for info in sorted(pkgutil.iter_modules(plugins.__path__), key=lambda i: i.name):
        if not info.name.startswith('_'):
            module = importlib.import_module(plugins.__name__ + '.' + info.name)
            register = getattr(module, 'register', None)
            if register is not None:
                register(catalog)
