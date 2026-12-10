"""Build JSON Schema objects for operation request and reply types.

The registry calls these functions to validate and publish operation types. They inspect
standard Python annotations and use edge types to describe shapes and report errors.

Spec: 01, 7.2 and A1.
"""

from __future__ import annotations

import dataclasses
import types
import typing
from collections.abc import Mapping
from datetime import datetime
from typing import Literal, cast, get_args, get_origin
from uuid import UUID

from mission_control.domain.surface.edge_types import JsonValue, RegistryError, SecretText


def unwrap_new_type(annotation: object) -> object:
    """Follow nested NewType annotations to the underlying type.

    Args:
        annotation: The annotation to inspect.

    Returns:
        The first underlying annotation that is not a NewType.
    """
    while isinstance(annotation, typing.NewType):
        annotation = annotation.__supertype__
    return annotation


def is_frozen_dataclass(annotation: object) -> bool:
    """Check whether an annotation is a frozen dataclass type.

    Args:
        annotation: The annotation to inspect.

    Returns:
        True for frozen dataclass types.
    """
    if not (isinstance(annotation, type) and dataclasses.is_dataclass(annotation)):
        return False
    return bool(getattr(annotation, "__dataclass_params__").frozen)  # noqa: B009 (a dataclass's own params)


def field_types(annotation: type) -> dict[str, object]:
    """Resolve the type hints of a dataclass.

    Args:
        annotation: The dataclass type whose hints to resolve.

    Returns:
        The resolved annotations by field name.

    Raises:
        RegistryError: A type hint could not be resolved.
    """
    try:
        return typing.get_type_hints(annotation)
    except Exception as error:  # a name the annotation cannot resolve
        raise RegistryError("bad_shape") from error


def _shape(
    annotation: object, bytes_ok: bool, seen: tuple[type, ...], fields_bytes_ok: bool = False
) -> dict[str, JsonValue]:
    if annotation is JsonValue:
        return {}
    if isinstance(annotation, typing.TypeAliasType):
        return _shape(annotation.__value__, bytes_ok, seen)
    if annotation is SecretText:
        return {"type": "string", "writeOnly": True}

    base = unwrap_new_type(annotation)
    origin = get_origin(annotation)
    if origin is Literal:
        return {"enum": [cast(JsonValue, value) for value in get_args(annotation)]}
    if origin in (typing.Union, types.UnionType):
        return {"anyOf": [_shape(member, bytes_ok, seen) for member in get_args(annotation)]}
    if origin in (tuple, frozenset):
        return _shape_of_array(annotation, origin, seen)
    if origin is Mapping:
        return _shape_of_mapping(annotation, seen)
    primitive = _shape_of_primitive(annotation, base, bytes_ok)
    if primitive is not None:
        return primitive
    if isinstance(annotation, type) and is_frozen_dataclass(annotation):
        return _shape_of_dataclass(annotation, seen, fields_bytes_ok)
    raise RegistryError("bad_shape")


def _shape_of_array(
    annotation: object, origin: type, seen: tuple[type, ...]
) -> dict[str, JsonValue]:
    arguments = get_args(annotation)
    if origin is tuple and (len(arguments) != 2 or arguments[1] is not Ellipsis):
        raise RegistryError("bad_shape")
    return {"type": "array", "items": _shape(arguments[0], False, seen)}


def _shape_of_mapping(annotation: object, seen: tuple[type, ...]) -> dict[str, JsonValue]:
    key, item = get_args(annotation)
    item_schema = _shape(item, False, seen)
    if get_origin(key) is Literal and all(isinstance(value, str) for value in get_args(key)):
        return {
            "type": "object",
            "propertyNames": _shape(key, False, seen),
            "additionalProperties": item_schema,
        }
    if unwrap_new_type(key) is not str:
        raise RegistryError("bad_shape")
    return {"type": "object", "additionalProperties": item_schema}


def _shape_of_primitive(
    annotation: object, base: object, bytes_ok: bool
) -> dict[str, JsonValue] | None:
    if annotation is None or annotation is type(None):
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
    return None


def _shape_of_dataclass(
    annotation: type, seen: tuple[type, ...], fields_bytes_ok: bool
) -> dict[str, JsonValue]:
    if annotation in seen:
        raise RegistryError("bad_shape")
    hints = field_types(annotation)
    properties: dict[str, JsonValue] = {}
    required: list[JsonValue] = []
    for field in dataclasses.fields(annotation):
        properties[field.name] = _shape(hints[field.name], fields_bytes_ok, (*seen, annotation))
        if field.default is dataclasses.MISSING and field.default_factory is dataclasses.MISSING:
            required.append(field.name)
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


def shape(
    annotation: object,
    *,
    bytes_ok: bool = True,
    seen: tuple[type, ...] = (),
    fields_bytes_ok: bool = True,
) -> dict[str, JsonValue]:
    """Build the JSON Schema for an operation type.

    Args:
        annotation: A type or generic annotation from the operation.
        bytes_ok: Whether the annotation may be the document's binary type.
        seen: Dataclasses already visited on the current path.
        fields_bytes_ok: Whether the annotation's dataclass fields may contain bytes.

    Returns:
        The JSON Schema object for the annotation.

    Raises:
        RegistryError: The annotation has no supported shape.
    """
    return _shape(annotation, bytes_ok, seen, fields_bytes_ok)
