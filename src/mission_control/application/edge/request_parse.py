"""The parsing of a request into an entry's request type (01, A5, `parse`), and the request id.

`parse` turns the body and the document a binder passed into the operation's frozen dataclass, or
raises `ParseError` with one of the reasons of `REQUEST_INVALID`; `parse_refusal` makes its refusal.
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
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Literal, get_args, get_origin
from uuid import UUID

from mission_control.application.edge.edge_codes import edge_refusal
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


def _describe(t: Any) -> str:
    origin = get_origin(t)
    if origin is Literal:
        return "one of " + ", ".join(f"`{value}`" for value in get_args(t))
    if origin in (typing.Union, types.UnionType):
        return " or ".join(_describe(arg) for arg in get_args(t))
    if origin in (tuple, frozenset):
        return "a list"
    if origin is Mapping:
        return "an object"
    while isinstance(t, typing.NewType):
        t = t.__supertype__
    known = {
        bool: "true or false",
        int: "an integer",
        float: "a number",
        str: "a string",
        UUID: "a UUID",
        datetime: "a date and time with its offset",
        type(None): "null",
    }
    if t is None:
        return "null"
    if dataclasses.is_dataclass(t):
        return "an object of the operation's form"
    return known.get(t, "a JSON value")


def _convert(t: Any, value: object) -> object:
    """The value as the field's type holds it, or _WrongType."""
    if t is JsonValue:
        return value
    if isinstance(t, typing.TypeAliasType):
        return _convert(t.__value__, value)
    origin = get_origin(t)
    if origin is Literal:
        if any(type(value) is type(option) and value == option for option in get_args(t)):
            return value
        raise _WrongType(_describe(t))
    if origin in (typing.Union, types.UnionType):
        for arg in get_args(t):
            try:
                return _convert(arg, value)
            except _WrongType:
                continue
        raise _WrongType(_describe(t))
    if origin in (tuple, frozenset):
        if not isinstance(value, list):
            raise _WrongType(_describe(t))
        items = [_convert(get_args(t)[0], item) for item in value]
        return tuple(items) if origin is tuple else frozenset(items)
    if origin is Mapping:
        if not isinstance(value, dict):
            raise _WrongType(_describe(t))
        key_type, item_type = get_args(t)
        return {_convert(key_type, key): _convert(item_type, item) for key, item in value.items()}
    base = t
    while isinstance(base, typing.NewType):
        base = base.__supertype__
    if base is None or base is type(None):
        if value is None:
            return None
        raise _WrongType("null")
    if base is bool:
        if isinstance(value, bool):
            return value
    elif base is int:
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    elif base is float:
        if isinstance(value, int | float) and not isinstance(value, bool):
            return float(value)
    elif base is str:
        if isinstance(value, str):
            return value
    elif base is UUID:
        if isinstance(value, str):
            try:
                return UUID(value)
            except ValueError:
                pass
    elif base is datetime:
        if isinstance(value, str):
            try:
                moment = datetime.fromisoformat(value)
            except ValueError:
                moment = None
            if moment is not None and moment.tzinfo is not None:
                return moment
    elif dataclasses.is_dataclass(base) and isinstance(base, type):
        if isinstance(value, dict):
            return _build(base, value)
    raise _WrongType(_describe(t))


def _build(t: type, value: Mapping[str, object]) -> object:
    hints = typing.get_type_hints(t)
    fields = {field.name: field for field in dataclasses.fields(t)}
    if set(value) - set(fields):
        raise _WrongType(_describe(t))
    built: dict[str, object] = {}
    for name, field in fields.items():
        if name in value:
            built[name] = _convert(hints[name], value[name])
        elif field.default is dataclasses.MISSING and field.default_factory is dataclasses.MISSING:
            raise _WrongType(_describe(t))
    return t(**built)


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
            values[key] = _convert(hints[key], value)
        except _WrongType as error:
            raise ParseError("wrong_type", key, error.expected) from error
    if document_field is not None and document is None:
        raise ParseError("document_missing", document_field)
    if document_field is None and document is not None:
        raise ParseError("document_unexpected")
    if document_field is not None:
        values[document_field] = document
    return request(**values)
