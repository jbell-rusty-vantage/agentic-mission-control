"""The parsing of a request into an entry's request type (01, A5, `parse`), and the request id.

`parse` turns the body and the document a binder passed into the operation's frozen dataclass, or
raises `ParseError` with one of the reasons of `REQUEST_INVALID`; `parse_refusal` makes its refusal.
`convert_value` turns one JSON value into its field's type through two tables of small converters
(by a generic type's origin, then by a plain type's base); `type_label` says a type in words.
`parse_checked` is validation layer 1 whole: `parse`, then the limits the spec declares
(`check_constraints`; the limit types are in domain/surface/constraints.py).
`reply_from_json` runs the same converter the other way for `missionctl`: a reply's JSON back into
its reply type, so the CLI renders what MCP renders (U17).
`accept_request_id` is the one rule of the request id (A5, step 0; R-01-55): the client's when it is
1 to 128 characters of `[A-Za-z0-9._:-]`, else a UUID version 7 minted here, with a refusal when
the client gave one of another form. `missionctl` imports this file with `dispatch_local`.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import time
import types
import typing
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any, Literal, get_args, get_origin
from uuid import UUID

from mission_control.application.edge.edge_codes import edge_refusal
from mission_control.domain.surface.constraints import Constraint, GivenWith
from mission_control.domain.surface.edge_types import JsonValue, Refusal

# The one ceiling on a whole request (01, A3, the table's note): a starting value above every
# owner's own limit.
MAX_REQUEST_BYTES = 8_388_608
_REQUEST_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}")


class ParseError(Exception):
    """`reason` is a reason of `REQUEST_INVALID`; `field` the field it names, where one is named;
    `expected` what the field's schema asks, for `wrong_type`; `why_key` the key of its sentence
    in `edge_codes.WHY` when it is not the reason's."""

    def __init__(
        self,
        reason: str,
        field: str | None = None,
        expected: str = "",
        why_key: str | None = None,
    ) -> None:
        super().__init__(reason if field is None else f"{reason}: {field}")
        self.reason = reason
        self.field = field
        self.expected = expected
        self.why_key = why_key


def parse_refusal(name: str, error: ParseError) -> Refusal:
    """The refusal `REQUEST_INVALID` of a request `parse` refused, its `why` naming the field."""
    return edge_refusal(
        "REQUEST_INVALID",
        name,
        reason=error.reason,
        why_key=error.why_key,
        field=error.field or "",
        expected=error.expected,
    )


class _WrongType(Exception):
    """A value that is not of its field's type; `expected` says the type in words."""

    def __init__(self, expected: str) -> None:
        super().__init__(expected)
        self.expected = expected


def is_request_id(value: str) -> bool:
    """True when a request id a client gave has the form of 5.3."""
    return _REQUEST_ID.fullmatch(value) is not None


def accept_request_id(given: str | None, what: str) -> tuple[str, Refusal | None]:
    """A5, step 0: the request id of a call. None given: a new UUID version 7, and no refusal. A
    given id of the form of 5.3: that id. Any other given id, the empty one included: a new id,
    and the refusal `REQUEST_INVALID`, `wrong_type`, under it, whose `what` begins with `what`."""
    if given is None:
        return mint_request_id(), None
    if is_request_id(given):
        return given, None
    refusal = edge_refusal("REQUEST_INVALID", what, reason="wrong_type", why_key="request_id")
    return mint_request_id(), refusal


def mint_request_id() -> str:
    """A new UUID version 7 (RFC 9562), as a string: 48 bits of Unix milliseconds, then random."""
    millis = time.time_ns() // 1_000_000
    random = int.from_bytes(os.urandom(10), "big")
    rand_a = (random >> 62) & 0xFFF  # 12 bits
    rand_b = random & ((1 << 62) - 1)  # 62 bits
    value = (millis & ((1 << 48) - 1)) << 80
    value |= 0x7 << 76  # the version
    value |= rand_a << 64
    value |= 0b10 << 62  # the variant
    value |= rand_b
    return str(UUID(int=value))


# How each plain type is said in a `wrong_type` sentence ("The field `limit` is not an integer").
_BASE_LABELS: Mapping[object, str] = {
    bool: "true or false",
    int: "an integer",
    float: "a number",
    str: "a string",
    UUID: "a UUID",
    datetime: "a date and time with its offset",
    type(None): "null",
}


def _base_of(field_type: Any) -> Any:
    """Return the type under any `NewType`, so `RunId` reads as `UUID`."""
    while isinstance(field_type, typing.NewType):
        field_type = field_type.__supertype__
    return field_type


def _is_union(origin: object) -> bool:
    return origin in (typing.Union, types.UnionType)


def type_label(field_type: Any) -> str:
    """Return a field's type in words, for the `wrong_type` sentence.

    Args:
        field_type: A field's annotation, as `typing.get_type_hints` resolves it.

    Returns:
        Words such as "an integer", "one of `a`, `b`" or "a UUID or null".
    """
    origin = get_origin(field_type)
    if origin is Literal:
        return "one of " + ", ".join(f"`{value}`" for value in get_args(field_type))
    if _is_union(origin):
        return " or ".join(type_label(argument) for argument in get_args(field_type))
    if origin in (tuple, frozenset):
        return "a list"
    if origin is Mapping:
        return "an object"
    base = _base_of(field_type)
    if base is None:
        return "null"
    if dataclasses.is_dataclass(base):
        return "an object of the operation's form"
    return _BASE_LABELS.get(base, "a JSON value")


def _to_literal(field_type: Any, value: object) -> object:
    """Accept a value equal to one of the literal's, of the same JSON type."""
    if any(type(value) is type(option) and value == option for option in get_args(field_type)):
        return value
    raise _WrongType(type_label(field_type))


def _to_union(field_type: Any, value: object) -> object:
    """Accept the value as the first member type that takes it, in declared order."""
    for member in get_args(field_type):
        try:
            return convert_value(member, value)
        except _WrongType:
            continue
    raise _WrongType(type_label(field_type))


def _to_list(field_type: Any, value: object) -> object:
    """Accept a JSON list as a tuple or a frozenset of the item type."""
    if not isinstance(value, list):
        raise _WrongType(type_label(field_type))
    items = [convert_value(get_args(field_type)[0], item) for item in value]
    return tuple(items) if get_origin(field_type) is tuple else frozenset(items)


def _to_mapping(field_type: Any, value: object) -> object:
    """Accept a JSON object, its keys and values each converted to their types."""
    if not isinstance(value, dict):
        raise _WrongType(type_label(field_type))
    key_type, item_type = get_args(field_type)
    return {
        convert_value(key_type, key): convert_value(item_type, item) for key, item in value.items()
    }


def _to_none(value: object) -> object:
    if value is None:
        return None
    raise _WrongType("null")


def _to_bool(value: object) -> object:
    if isinstance(value, bool):
        return value
    raise _WrongType(_BASE_LABELS[bool])


def _to_int(value: object) -> object:
    # A JSON `true` is a bool in Python, and a bool is an int: it is never a count.
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    raise _WrongType(_BASE_LABELS[int])


def _to_float(value: object) -> object:
    if isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    raise _WrongType(_BASE_LABELS[float])


def _to_str(value: object) -> object:
    if isinstance(value, str):
        return value
    raise _WrongType(_BASE_LABELS[str])


def _to_uuid(value: object) -> object:
    if isinstance(value, str):
        try:
            return UUID(value)
        except ValueError:
            pass
    raise _WrongType(_BASE_LABELS[UUID])


def _to_datetime(value: object) -> object:
    # A moment without its offset names no instant, so it is refused rather than guessed.
    if isinstance(value, str):
        try:
            moment = datetime.fromisoformat(value)
        except ValueError:
            moment = None
        if moment is not None and moment.tzinfo is not None:
            return moment
    raise _WrongType(_BASE_LABELS[datetime])


def _to_dataclass(request_type: type, value: object) -> object:
    """Build a frozen dataclass from a JSON object: no unknown key, every required one given."""
    if not isinstance(value, dict):
        raise _WrongType(type_label(request_type))
    hints = typing.get_type_hints(request_type)
    declared = {field.name: field for field in dataclasses.fields(request_type)}
    if set(value) - set(declared):
        raise _WrongType(type_label(request_type))
    built: dict[str, object] = {}
    for name, field in declared.items():
        if name in value:
            built[name] = convert_value(hints[name], value[name])
        elif field.default is dataclasses.MISSING and field.default_factory is dataclasses.MISSING:
            raise _WrongType(type_label(request_type))
    return request_type(**built)


# A generic type's converter, by its origin; each takes the whole annotation and the value.
_BY_ORIGIN: Mapping[object, Callable[[Any, object], object]] = {
    Literal: _to_literal,
    typing.Union: _to_union,
    types.UnionType: _to_union,
    tuple: _to_list,
    frozenset: _to_list,
    Mapping: _to_mapping,
}

# A plain type's converter, by the type under any NewType; each takes the value.
_BY_BASE: Mapping[object, Callable[[object], object]] = {
    None: _to_none,
    type(None): _to_none,
    bool: _to_bool,
    int: _to_int,
    float: _to_float,
    str: _to_str,
    UUID: _to_uuid,
    datetime: _to_datetime,
}


def convert_value(field_type: Any, value: object) -> object:
    """Return a JSON value as its field's type holds it.

    In order: a `JsonValue` field takes any value; a type alias is unwrapped; a generic type is
    converted by its origin; a plain type by its base under any `NewType`; a frozen dataclass is
    built from an object.

    Args:
        field_type: The field's annotation.
        value: The JSON value the caller sent.

    Returns:
        The converted value.

    Raises:
        _WrongType: The value is not of the field's type.
    """
    if field_type is JsonValue:
        return value
    if isinstance(field_type, typing.TypeAliasType):
        return convert_value(field_type.__value__, value)
    by_origin = _BY_ORIGIN.get(get_origin(field_type))
    if by_origin is not None:
        return by_origin(field_type, value)
    base = _base_of(field_type)
    by_base = _BY_BASE.get(base)
    if by_base is not None:
        return by_base(value)
    if dataclasses.is_dataclass(base) and isinstance(base, type):
        return _to_dataclass(base, value)
    raise _WrongType(type_label(field_type))


class ReplyUnreadable(ValueError):
    """A reply's JSON does not fit its declared type (a client of another release)."""


def reply_from_json(reply_type: type, value: JsonValue) -> object:
    """Rebuild a typed reply from its JSON, with the converter `parse` uses for requests.

    `missionctl` receives a reply as the envelope's JSON and rebuilds it to run the operation's
    renderer, so its text equals the text the server renders from the typed reply (U17).

    Args:
        reply_type: The operation's reply type.
        value: The envelope's `reply`.

    Returns:
        The reply, as the handler returned it.

    Raises:
        ReplyUnreadable: The JSON does not fit the type; the server is of another release.
    """
    try:
        return convert_value(reply_type, value)
    except _WrongType as error:
        raise ReplyUnreadable(f"the reply is not {error.expected}") from error


def _size(fields: JsonValue, document: bytes | None) -> int:
    text = json.dumps(fields, ensure_ascii=False, separators=(",", ":"), default=str)
    return len(text.encode("utf-8")) + (len(document) if document is not None else 0)


def parse(
    request: type,
    fields: JsonValue,
    document: bytes | None,
    document_field: str | None,
) -> Any:
    """A5, `parse`: the request, built from the body and the document's bytes, unchanged. The body
    is any JSON value the binder read; one that is not an object is refused `wrong_type` once the
    size is known, before any field is read. Raises ParseError, the reasons in the order of A5."""
    if _size(fields, document) > MAX_REQUEST_BYTES:
        raise ParseError("request_too_large")
    if not isinstance(fields, dict):
        raise ParseError("wrong_type", why_key="request_not_an_object")
    declared = {field.name: field for field in dataclasses.fields(request)}
    for key in fields:
        if key not in declared or key == document_field:
            raise ParseError("unknown_field", key)
    for name, field in declared.items():
        if name == document_field:
            continue
        no_default = (
            field.default is dataclasses.MISSING and field.default_factory is dataclasses.MISSING
        )
        if no_default and name not in fields:
            raise ParseError("missing_field", name)
    hints = typing.get_type_hints(request)
    values: dict[str, object] = {}
    for key, value in fields.items():
        try:
            values[key] = convert_value(hints[key], value)
        except _WrongType as error:
            raise ParseError("wrong_type", key, error.expected) from error
    if document_field is not None and document is None:
        raise ParseError("document_missing", document_field)
    if document_field is None and document is not None:
        raise ParseError("document_unexpected")
    if document_field is not None:
        values[document_field] = document
    return request(**values)


def _value_at(request: object, path: str) -> object:
    """Return the value a field path names; None when any part on the way is not given."""
    current: object = request
    for part in path.split("."):
        if current is None:
            return None
        current = getattr(current, part)
    return current


def check_constraints(request: object, constraints: Mapping[str, tuple[Constraint, ...]]) -> None:
    """Hold a parsed request to its declared limits.

    A field left at None is not given, so it is not checked; a `GivenWith` asks that its partner
    is given too.

    Args:
        request: The request `parse` built.
        constraints: The limits by field path (`BoundOperation.constraints`).

    Raises:
        ParseError: `wrong_type` naming the field and the limit it breaks, or `missing_field`
            naming the partner a `GivenWith` needs.
    """
    for path, rules in constraints.items():
        value = _value_at(request, path)
        if value is None:
            continue
        for rule in rules:
            if isinstance(rule, GivenWith):
                if _value_at(request, rule.other) is None:
                    raise ParseError("missing_field", rule.other)
            elif not rule.allows(value):
                raise ParseError("wrong_type", path, rule.expected())


def parse_checked(
    request: type,
    fields: JsonValue,
    document: bytes | None,
    document_field: str | None,
    constraints: Mapping[str, tuple[Constraint, ...]],
) -> Any:
    """Validation layer 1, whole: `parse`, then the declared limits.

    Args:
        request: The operation's request dataclass.
        fields: The body as the binder read it.
        document: The document's bytes, when one was sent.
        document_field: The request field that holds the document, if any.
        constraints: The limits by field path.

    Returns:
        The request, built and within its limits.

    Raises:
        ParseError: Any refusal of `parse` or of `check_constraints`; the dispatcher turns it
            into REQUEST_INVALID.
    """
    parsed = parse(request, fields, document, document_field)
    check_constraints(parsed, constraints)
    return parsed
