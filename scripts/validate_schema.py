"""Dependency-free JSON Schema validator for the subset used by the skill.

Supported keywords: $ref, type (single or list), const, enum, required,
properties, additionalProperties (bool), items, pattern, minimum, maximum,
minItems, maxItems, minLength.

The evaluation image is not guaranteed to ship `jsonschema`, so the skill
validates its own output with this module.

CLI: python validate_schema.py <schema.json> <doc.json> [doc2.json ...]
"""
import json
import re
import sys


class SchemaError(Exception):
    pass


def _type_ok(node, t):
    if t == "object":
        return isinstance(node, dict)
    if t == "array":
        return isinstance(node, list)
    if t == "string":
        return isinstance(node, str)
    if t == "boolean":
        return isinstance(node, bool)
    if t == "integer":
        return isinstance(node, int) and not isinstance(node, bool)
    if t == "number":
        return isinstance(node, (int, float)) and not isinstance(node, bool)
    if t == "null":
        return node is None
    raise SchemaError(f"unsupported type {t}")


def check(node, schema, root, path="$"):
    if "$ref" in schema:
        target = root
        for part in schema["$ref"].lstrip("#/").split("/"):
            target = target[part]
        return check(node, target, root, path)

    t = schema.get("type")
    if t is not None:
        types = t if isinstance(t, list) else [t]
        if node is not None or "null" not in types:
            if not any(_type_ok(node, x) for x in types):
                raise SchemaError(f"{path}: expected {types}, got {type(node).__name__}")

    if "const" in schema and node != schema["const"]:
        raise SchemaError(f"{path}: expected const {schema['const']!r}, got {node!r}")
    if "enum" in schema and node not in schema["enum"]:
        raise SchemaError(f"{path}: {node!r} not in enum")

    if isinstance(node, str):
        if "minLength" in schema and len(node) < schema["minLength"]:
            raise SchemaError(f"{path}: shorter than {schema['minLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], node):
            raise SchemaError(f"{path}: does not match {schema['pattern']}")

    if isinstance(node, (int, float)) and not isinstance(node, bool):
        if "minimum" in schema and node < schema["minimum"]:
            raise SchemaError(f"{path}: below minimum {schema['minimum']}")
        if "maximum" in schema and node > schema["maximum"]:
            raise SchemaError(f"{path}: above maximum {schema['maximum']}")

    if isinstance(node, dict):
        for key in schema.get("required", []):
            if key not in node:
                raise SchemaError(f"{path}: missing required '{key}'")
        props = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            extra = sorted(set(node) - set(props))
            if extra:
                raise SchemaError(f"{path}: unexpected keys {extra}")
        for key, val in node.items():
            if key in props:
                check(val, props[key], root, f"{path}.{key}")

    if isinstance(node, list):
        if "minItems" in schema and len(node) < schema["minItems"]:
            raise SchemaError(f"{path}: fewer than {schema['minItems']} items")
        if "maxItems" in schema and len(node) > schema["maxItems"]:
            raise SchemaError(f"{path}: more than {schema['maxItems']} items")
        item_schema = schema.get("items")
        if item_schema:
            for i, item in enumerate(node):
                check(item, item_schema, root, f"{path}[{i}]")


def validate_doc(doc, schema_path):
    root = json.load(open(schema_path, encoding="utf-8"))
    check(doc, root, root)
    return True


def main(argv):
    if len(argv) < 3:
        print("usage: validate_schema.py <schema.json> <doc.json> [...]", file=sys.stderr)
        return 2
    schema_path = argv[1]
    failures = 0
    for p in argv[2:]:
        try:
            validate_doc(json.load(open(p, encoding="utf-8")), schema_path)
            print(f"PASS {p}")
        except SchemaError as exc:
            failures += 1
            print(f"FAIL {p}: {exc}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
