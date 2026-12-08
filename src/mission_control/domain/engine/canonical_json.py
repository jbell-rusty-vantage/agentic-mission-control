"""The canonical form of 03's section A8, and the hashes made over it (RFC 8785).

    write_canonical(value) -> bytes       RFC 8785 JSON of a JSON value, UTF-8
    encode_value(value) -> object         A8's canonical form of a dataclass, a union or a set
    decode_value(kind, value) -> object   the form read backwards, by the declared types
    hash_bytes(data) -> Hash              `sha256:` and 64 hex digits over raw bytes
    hash_canonical(value) -> Hash         the same over `write_canonical(encode_value(value))`

A dataclass is an object of its fields by name, a Python name with a trailing underscore written
without it; None is null; a set is a sorted list; bytes are base64; a UUID is its lower-case text;
`Quorum` and `Group` are written as the manifest writes them (`{"quorum": {...}}`). Pure.
"""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import json
import math
import types
import typing
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import NewType
from uuid import UUID

Hash = NewType("Hash", str)  # `sha256:` and 64 hex digits (03, 7.6)

# A8: a union is the object of the member it holds, and `JoinRule`'s two objects are written as the
# manifest writes them, under their one key. Their classes say so with this attribute.
WRAP_KEY = "__manifest_key__"


def hash_bytes(data: bytes) -> Hash:
    """The hash of raw bytes: a manifest's or a fragment's, or a body stored by content."""
    return Hash("sha256:" + hashlib.sha256(data).hexdigest())


def hash_canonical(value: object) -> Hash:
    """The hash of the RFC 8785 canonical JSON of a value, after A8's canonical form."""
    return hash_bytes(write_canonical(encode_value(value)))


def encode_value(value: object) -> object:
    """A8's canonical form of a value, as plain JSON values (dict, list, str, int, float, bool,
    None). A field whose name ends in `_` is written without it."""
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, bytes):
        return base64.b64encode(value).decode("ascii")
    if isinstance(value, datetime):
        if value.utcoffset() is None:
            raise CanonicalFormError("a canonical timestamp needs an offset")
        return value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")
    if isinstance(value, UUID):
        return str(value)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        body = {
            field.name.rstrip("_"): encode_value(getattr(value, field.name))
            for field in dataclasses.fields(value)
            if not (
                field.metadata.get("omit_default") and getattr(value, field.name) == field.default
            )
        }
        key = getattr(type(value), WRAP_KEY, None)
        return {key: body} if isinstance(key, str) else body
    if isinstance(value, Mapping):
        return {str(k): encode_value(v) for k, v in value.items()}
    if isinstance(value, set | frozenset):
        items = [encode_value(item) for item in value]
        return sorted(items, key=write_canonical)
    if isinstance(value, Sequence):
        return [encode_value(item) for item in value]
    raise TypeError(f"no canonical form for {type(value).__name__}")


def write_canonical(value: object) -> bytes:
    """RFC 8785 JSON of a JSON value: keys sorted by UTF-16 code units, no white space,
    ECMAScript numbers, UTF-8."""
    return _write(value).encode("utf-8")


def _write(value: object) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return _write_number(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, Mapping):
        keys = sorted((str(k) for k in value), key=lambda k: k.encode("utf-16-be"))
        return "{" + ",".join(f"{_write(k)}:{_write(value[k])}" for k in keys) + "}"
    if isinstance(value, list | tuple):
        return "[" + ",".join(_write(item) for item in value) + "]"
    raise TypeError(f"not a JSON value: {type(value).__name__}")


def _write_number(number: float) -> str:
    """ECMAScript's Number::toString, which RFC 8785 requires: the shortest digits that read back
    the same, positional between 1e-7 and 1e21, else exponential."""
    if math.isnan(number) or math.isinf(number):
        raise ValueError("RFC 8785 has no form for NaN or Infinity")
    if number == 0:
        return "0"
    sign = "-" if number < 0 else ""
    mantissa, _, exponent = repr(abs(number)).partition("e")
    whole, _, fraction = mantissa.partition(".")
    digits = (whole + fraction).lstrip("0")
    # The decimal exponent n of ECMAScript: the value is 0.digits * 10**n.
    point = len(whole) + (int(exponent) if exponent else 0)
    if whole == "0":  # 0.000123 -> digits "123", the point after the leading zeros of the fraction
        point = (int(exponent) if exponent else 0) - (len(fraction) - len(fraction.lstrip("0")))
    digits = digits.rstrip("0") or "0"
    k, n = len(digits), point
    if k <= n <= 21:
        return sign + digits + "0" * (n - k)
    if 0 < n <= 21:
        return sign + digits[:n] + "." + digits[n:]
    if -6 < n <= 0:
        return sign + "0." + "0" * (-n) + digits
    exp = n - 1
    sign_e = "+" if exp >= 0 else "-"
    head = digits[0] + ("." + digits[1:] if k > 1 else "")
    return f"{sign}{head}e{sign_e}{abs(exp)}"


# --- the form read backwards (A8): every union told apart by its JSON type ------------------------


class CanonicalFormError(ValueError):
    """A JSON value that is not the canonical form of the type it is read as."""


def decode_value(kind: object, value: object, *, ignore_extra: bool = False) -> object:
    """The value of the declared type `kind` whose canonical form is `value`. A union is told
    apart by the JSON type of the value, and `JoinRule`'s two objects by their one key, so no tag
    is needed (A8). Raises CanonicalFormError where the value fits no member."""
    origin = typing.get_origin(kind)
    if kind is typing.Any or kind is object:
        return value
    if isinstance(kind, typing.TypeAliasType):
        return decode_value(kind.__value__, value, ignore_extra=ignore_extra)
    if kind is UUID:
        if not isinstance(value, str):
            raise CanonicalFormError("a UUID is a string")
        try:
            parsed = UUID(value)
        except ValueError as error:
            raise CanonicalFormError(f"{value!r} is not a UUID") from error
        if str(parsed) != value:
            raise CanonicalFormError(f"{value!r} is not a canonical UUID")
        return parsed
    supertype = getattr(kind, "__supertype__", None)
    if supertype is not None:  # a NewType
        return decode_value(supertype, value, ignore_extra=ignore_extra)
    if origin is typing.Literal:
        if value not in typing.get_args(kind):
            raise CanonicalFormError(f"{value!r} is not one of {typing.get_args(kind)}")
        return value
    if origin in (typing.Union, types.UnionType):
        return _from_union(typing.get_args(kind), value, ignore_extra)
    if kind in (str, int, float, bool):
        return _from_scalar(kind, value)
    if kind is type(None):
        if value is not None:
            raise CanonicalFormError(f"{value!r} is not null")
        return None
    if kind is bytes:
        if not isinstance(value, str):
            raise CanonicalFormError("bytes are base64 text")
        return base64.b64decode(value)
    if isinstance(kind, type) and dataclasses.is_dataclass(kind):
        return _from_dataclass(kind, value, ignore_extra)
    args = typing.get_args(kind)
    if origin in (dict, Mapping, typing.Mapping) or kind in (dict, Mapping):
        if not isinstance(value, dict):
            raise CanonicalFormError(f"{value!r} is not an object")
        inner = args[1] if len(args) == 2 else object
        return {k: decode_value(inner, v, ignore_extra=ignore_extra) for k, v in value.items()}
    if origin in (tuple, list, Sequence, typing.Sequence, frozenset, set):
        if not isinstance(value, list):
            raise CanonicalFormError(f"{value!r} is not a list")
        if origin is tuple and args and args[-1] is not Ellipsis:
            return tuple(
                decode_value(a, v, ignore_extra=ignore_extra)
                for a, v in zip(args, value, strict=True)
            )
        inner = args[0] if args else object
        items = [decode_value(inner, v, ignore_extra=ignore_extra) for v in value]
        if origin is list:
            return items
        return frozenset(items) if origin in (frozenset, set) else tuple(items)
    raise CanonicalFormError(f"no reading of {kind!r}")


def _from_scalar(kind: type, value: object) -> object:
    if kind is float and isinstance(value, int) and not isinstance(value, bool):
        return float(value)
    if kind in (int, float) and isinstance(value, bool):
        raise CanonicalFormError(f"{value!r} is a boolean")
    if not isinstance(value, kind):
        raise CanonicalFormError(f"{value!r} is not {kind.__name__}")
    return value


def _from_union(members: tuple[object, ...], value: object, ignore_extra: bool) -> object:
    for member in members:
        key = getattr(member, WRAP_KEY, None)
        if isinstance(key, str) and isinstance(value, dict) and set(value) == {key}:
            return _from_dataclass(member, value[key], ignore_extra)  # type: ignore[arg-type]
    for member in members:
        if getattr(member, WRAP_KEY, None) is not None:
            continue
        try:
            return decode_value(member, value, ignore_extra=ignore_extra)
        except CanonicalFormError:
            continue
    raise CanonicalFormError(f"{value!r} fits no member of {members!r}")


def _from_dataclass(kind: type, value: object, ignore_extra: bool) -> object:
    if not isinstance(value, dict):
        raise CanonicalFormError(f"{value!r} is not an object of {kind.__name__}")
    hints = typing.get_type_hints(kind)
    fields = {f.name: f for f in dataclasses.fields(kind)}
    written = {name.rstrip("_"): name for name in fields}
    if not ignore_extra and set(value) - set(written):
        raise CanonicalFormError(
            f"{kind.__name__} has no field {sorted(set(value) - set(written))}"
        )
    # A later field can explicitly opt in to its dataclass default for older sealed records.
    missing = [
        key
        for key, name in written.items()
        if key not in value and not fields[name].metadata.get("canonical_default")
    ]
    if missing:
        raise CanonicalFormError(f"{kind.__name__} lacks the field {missing}")
    return kind(
        **{
            name: decode_value(hints[name], value[key], ignore_extra=ignore_extra)
            for key, name in written.items()
            if key in value
        }
    )
