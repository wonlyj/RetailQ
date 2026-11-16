"""Strict JSON Schema validation without network or filesystem retrieval."""
import json

from jsonschema import Draft7Validator, Draft202012Validator
from jsonschema.exceptions import SchemaError
from referencing import Registry
from referencing.exceptions import NoSuchResource

from retailq.tools.contracts import ValidationIssue

_DRAFTS = {
    'https://json-schema.org/draft/2020-12/schema': Draft202012Validator,
    'http://json-schema.org/draft-07/schema#': Draft7Validator,
    'http://json-schema.org/draft-07/schema': Draft7Validator,
}


def _deny_retrieval(uri):
    raise NoSuchResource(ref=uri)


def _validator(schema):
    if not isinstance(schema, dict):
        raise ValueError('tool schema must be an object')
    cls = _DRAFTS.get(schema.get('$schema', 'https://json-schema.org/draft/2020-12/schema'))
    if cls is None:
        raise ValueError('unsupported JSON Schema dialect')
    return cls(schema, registry=Registry(retrieve=_deny_retrieval))


def check_schema(schema: dict) -> None:
    validator = _validator(schema)
    try:
        validator.check_schema(schema)
        # Reject remote references at registration, not only when a branch is used.
        def walk(value):
            if isinstance(value, dict):
                for key, item in value.items():
                    if key in ('$ref', '$dynamicRef') and (not isinstance(item, str) or not item.startswith('#')):
                        raise ValueError('only local JSON Schema references are supported')
                    walk(item)
            elif isinstance(value, list):
                for item in value:
                    walk(item)
        walk(schema)
    except SchemaError as exc:
        raise ValueError('invalid tool JSON Schema') from exc


def validate_arguments(schema: dict, arguments: object) -> tuple[ValidationIssue, ...]:
    try:
        json.dumps(arguments, ensure_ascii=False, allow_nan=False)
    except (ValueError, TypeError):
        return (ValidationIssue('$', 'json', '参数必须为合法 JSON 数据。'),)
    issues = []
    for error in _validator(schema).iter_errors(arguments):
        path = '$' + ''.join(f'[{p}]' if isinstance(p, int) else '.' + p for p in error.absolute_path)
        # The constraint is useful; the raw instance can contain confidential data.
        limit = json.dumps(error.validator_value, ensure_ascii=False)
        issues.append(ValidationIssue(path, str(error.validator), f'参数{path}不满足{error.validator}约束：{limit[:300]}'))
        if len(issues) >= 20:
            break
    return tuple(issues)
