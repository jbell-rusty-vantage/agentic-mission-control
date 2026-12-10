"""The JSON Schema shapes of operation request and reply types."""

from __future__ import annotations

import dataclasses
import types
import typing
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Literal, cast, get_args, get_origin
from uuid import UUID

from mission_control.domain.surface.edge_types import JsonValue, RegistryError, SecretText


def unwrap_new_type(t: Any) -> Any:
    while isinstance(t, typing.NewType):
        t = t.__supertype__
    return t


def is_frozen_dataclass(t: Any) -> bool:
    if not (isinstance(t, type) and dataclasses.is_dataclass(t)):
        return False
    return bool(getattr(t, "__dataclass_params__").frozen)  # noqa: B009 (a dataclass's own params)


def field_types(t: type) -> dict[str, Any]:
    try:
        return typing.get_type_hints(t)
    except Exception as error:  # a name the annotation cannot resolve
        raise RegistryError("bad_shape") from error


def shape_annotation(
    t: Any, bytes_ok: bool, seen: tuple[type, ...], fields_bytes_ok: bool = False
) -> dict[str, JsonValue]:
    """The schema of `t`; `bytes_ok` allows `t` to be `bytes`, and `fields_bytes_ok` allows a
    field of a frozen dataclass `t` to be."""
    if t is JsonValue:
        return {}
    if isinstance(t, typing.TypeAliasType):
        return shape_annotation(t.__value__, bytes_ok, seen)
    if t is SecretText:
        return {"type": "string", "writeOnly": True}
    base = unwrap_new_type(t)
    origin = get_origin(t)
    if origin is Literal:
        return {"enum": [cast(JsonValue, value) for value in get_args(t)]}
    if origin in (typing.Union, types.UnionType):
        return {"anyOf": [shape_annotation(arg, bytes_ok, seen) for arg in get_args(t)]}
    if origin in (tuple, frozenset):
        args = get_args(t)
        if origin is tuple and (len(args) != 2 or args[1] is not Ellipsis):
            raise RegistryError("bad_shape")
        return {"type": "array", "items": shape_annotation(args[0], False, seen)}
    if origin is Mapping:
        key, item = get_args(t)
        item_schema = shape_annotation(item, False, seen)
        if get_origin(key) is Literal and all(isinstance(k, str) for k in get_args(key)):
            return {
                "type": "object",
                "propertyNames": shape_annotation(key, False, seen),
                "additionalProperties": item_schema,
            }
        if unwrap_new_type(key) is not str:
            raise RegistryError("bad_shape")
        return {"type": "object", "additionalProperties": item_schema}
    if t is None or t is type(None):
        return {"type": "null"}
    if base is bool:
        return {"type": "boolean"}
    if base is int:
        return {"type": "integer"}
    if base is float:
        return {"type": "number"}
    if base is str:
        return {"type": "string"}
    if base is UUID:
        return {"type": "string", "format": "uuid"}
    if base is datetime:
        return {"type": "string", "format": "date-time"}
    if base is bytes:
        if not bytes_ok:
            raise RegistryError("bad_shape")
        return {"type": "string", "contentEncoding": "binary"}
    if is_frozen_dataclass(t):
        if t in seen:
            raise RegistryError("bad_shape")
        hints = field_types(t)
        properties: dict[str, JsonValue] = {}
        required: list[JsonValue] = []
        for field in dataclasses.fields(t):
            properties[field.name] = shape_annotation(
                hints[field.name], fields_bytes_ok, (*seen, t)
            )
            if (
                field.default is dataclasses.MISSING
                and field.default_factory is dataclasses.MISSING
            ):
                required.append(field.name)
        return {
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        }
    raise RegistryError("bad_shape")


def shape(t: type) -> dict[str, JsonValue]:
    """`shape(t)` of 7.2: the JSON Schema object (2020-12) of a type of the table. A frozen
    dataclass's own fields, and `bytes` itself, give the schema of the table; A1 holds where a
    `bytes` field may stand. Raises RegistryError("bad_shape") for a type outside the table."""
    return shape_annotation(t, True, (), fields_bytes_ok=True)
