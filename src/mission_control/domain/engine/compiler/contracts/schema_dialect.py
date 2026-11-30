"""The schema dialect of 03's section 5.7 (O-03-1), and what a schema shows (A4).

    find_outside_dialect(document) -> [(keyword, pointer)]  each keyword outside the dialect
    find_schema_at(document, pointer) -> schema | None       the schema a pointer reaches
    allows_pointer(document, pointer) -> bool                A4's rule
    emits_field(document, field) -> bool                     a property of an object schema
    list_properties(document) -> [name]                      its top-level properties, sorted
    compare_fact_type(fact_type, schema) -> bool | None      None: the schema gives no type

A pointer inside a schema is plain RFC 6901. Pure.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from mission_control.domain.engine.compiler.manifest_pointer import escape, split

ALLOWED = frozenset(
    {
        "type",
        "properties",
        "required",
        "additionalProperties",
        "items",
        "enum",
        "const",
        "minimum",
        "maximum",
        "minLength",
        "maxLength",
        "minItems",
        "maxItems",
        "pattern",
        "format",
        "title",
        "description",
        "$defs",
        "$ref",
        "$schema",
    }
)
TYPES = frozenset({"object", "array", "string", "integer", "number", "boolean", "null"})
FORMATS = frozenset({"date", "date-time", "uri", "uuid"})
DIALECT_SCHEMA = "https://json-schema.org/draft/2020-12/schema"
DEFS_PREFIX = "#/$defs/"


def is_object_schema(schema: Mapping[str, object]) -> bool:
    kind = schema.get("type")
    return (
        kind == "object" or "properties" in schema or (isinstance(kind, list) and "object" in kind)
    )


def find_outside_dialect(document: Mapping[str, object]) -> list[tuple[str, str]]:
    """Every keyword outside the dialect, with its pointer inside the schema document, in the
    order of a walk from the root."""
    found: list[tuple[str, str]] = []
    defs = document.get("$defs")
    names = set(defs) if isinstance(defs, Mapping) else set()
    recursive = _recursive_defs(defs if isinstance(defs, Mapping) else {})
    _walk(document, "", found, names, recursive, at_root=True)
    return found


def _walk(
    schema: object,
    at: str,
    found: list[tuple[str, str]],
    names: set[str],
    recursive: set[str],
    *,
    at_root: bool = False,
) -> None:
    if not isinstance(schema, Mapping):
        return
    for keyword, value in schema.items():
        here = f"{at}/{escape(str(keyword))}"
        if keyword not in ALLOWED:
            found.append((str(keyword), here))
            continue
        if keyword == "type" and not _type_allowed(value):
            found.append(("type", here))
        elif keyword == "format" and value not in FORMATS:
            found.append(("format", here))
        elif keyword == "$schema" and (not at_root or value != DIALECT_SCHEMA):
            found.append(("$schema", here))
        elif keyword == "$defs" and not at_root:
            found.append(("$defs", here))
        elif keyword == "$ref":
            target = value[len(DEFS_PREFIX) :] if isinstance(value, str) else ""
            if (
                not isinstance(value, str)
                or not value.startswith(DEFS_PREFIX)
                or target not in names
            ) or target in recursive:
                found.append(("$ref", here))
        elif keyword == "additionalProperties" and value is not False:
            found.append(("additionalProperties", here))
    if is_object_schema(schema) and "additionalProperties" not in schema and "$ref" not in schema:
        found.append(("additionalProperties", f"{at}/additionalProperties"))
    properties = schema.get("properties")
    if isinstance(properties, Mapping):
        for name, sub in properties.items():
            _walk(sub, f"{at}/properties/{escape(str(name))}", found, names, recursive)
    if "items" in schema:
        _walk(schema["items"], f"{at}/items", found, names, recursive)
    defs = schema.get("$defs")
    if at_root and isinstance(defs, Mapping):
        for name, sub in defs.items():
            _walk(sub, f"{at}/$defs/{escape(str(name))}", found, names, recursive)


def _type_allowed(value: object) -> bool:
    if isinstance(value, str):
        return value in TYPES
    if isinstance(value, list) and len(value) == 2 and "null" in value:
        other = [v for v in value if v != "null"]
        return len(other) == 1 and other[0] in TYPES
    return False


def _refs_in(schema: object) -> list[str]:
    out: list[str] = []
    if isinstance(schema, Mapping):
        ref = schema.get("$ref")
        if isinstance(ref, str) and ref.startswith(DEFS_PREFIX):
            out.append(ref[len(DEFS_PREFIX) :])
        for key, value in schema.items():
            if key == "properties" and isinstance(value, Mapping):
                for sub in value.values():
                    out += _refs_in(sub)
            elif key == "items":
                out += _refs_in(value)
    return out


def _recursive_defs(defs: Mapping[str, object]) -> set[str]:
    """The entries of `$defs` whose `$ref`s reach themselves."""
    edges = {name: set(_refs_in(sub)) for name, sub in defs.items()}
    recursive: set[str] = set()
    for start, reached in edges.items():
        seen: set[str] = set()
        stack = list(reached)
        while stack:
            name = stack.pop()
            if name == start:
                recursive.add(start)
                break
            if name in seen or name not in edges:
                continue
            seen.add(name)
            stack += edges[name]
    return recursive


def _follow(document: Mapping[str, object], schema: object) -> Mapping[str, object] | None:
    """The schema itself, or the entry of `$defs` its `$ref` names, followed a bounded number of
    times."""
    for _ in range(16):
        if not isinstance(schema, Mapping):
            return None
        ref = schema.get("$ref")
        if not isinstance(ref, str):
            return schema
        defs = document.get("$defs")
        if not ref.startswith(DEFS_PREFIX) or not isinstance(defs, Mapping):
            return None
        schema = defs.get(ref[len(DEFS_PREFIX) :])
    return None


def find_schema_at(document: Mapping[str, object], pointer: str) -> Mapping[str, object] | None:
    """The schema a pointer reaches when each token, walked from the root and through `$ref`, is a
    name in `properties` of an object schema or a position in an array schema (A4); None when the
    schema shows it cannot exist."""
    node = _follow(document, document)
    for token in split(pointer):
        if node is None:
            return None
        properties = node.get("properties")
        if is_object_schema(node) and isinstance(properties, Mapping) and token in properties:
            node = _follow(document, properties[token])
        elif token.isdigit() and "items" in node:
            node = _follow(document, node["items"])
        else:
            return None
    return node


def allows_pointer(document: Mapping[str, object], pointer: str) -> bool:
    return find_schema_at(document, pointer) is not None


def emits_field(document: Mapping[str, object], field: str, *, row: bool = False) -> bool:
    """A schema emits a field when it is an object schema with that name in `properties`; for a
    `collection`, the row's schema (its `items`) is judged."""
    node = _follow(document, document)
    if row and node is not None and "items" in node:
        node = _follow(document, node["items"])
    if node is None or not is_object_schema(node):
        return False
    properties = node.get("properties")
    return isinstance(properties, Mapping) and field in properties


def list_properties(document: Mapping[str, object]) -> Sequence[str]:
    node = _follow(document, document)
    properties = node.get("properties") if node is not None else None
    return sorted(properties) if isinstance(properties, Mapping) else []


def compare_fact_type(fact_type: str, schema: Mapping[str, object]) -> bool | None:
    """Whether a fact's type agrees with the schema's at its pointer (A4); None when the schema
    gives no type there, which is not compared."""
    written = schema.get("type")
    if written is None:
        return None
    kinds = [k for k in (written if isinstance(written, list) else [written]) if k != "null"]

    def one(kind: object) -> bool:
        if fact_type == "integer":
            return kind == "integer"
        if fact_type == "number":
            return kind in ("number", "integer")
        if fact_type == "string":
            return kind == "string"
        if fact_type == "boolean":
            return kind == "boolean"
        if fact_type == "list_of_string":
            items = schema.get("items")
            return kind == "array" and isinstance(items, Mapping) and items.get("type") == "string"
        return False

    return any(one(kind) for kind in kinds)
