"""The canonical form of 03's section A8, and the hashes made over it (RFC 8785).

    canonical_bytes(value) -> bytes        RFC 8785 JSON of a JSON value, UTF-8
    to_json_value(value) -> object         A8's canonical form of a dataclass, a union or a set, as
    JSON
    hash_bytes(data) -> Hash               `sha256:` and 64 hex digits over raw bytes
    hash_canonical(value) -> Hash          the same over `canonical_bytes(to_json_value(value))`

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
from collections.abc import Mapping, Sequence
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
    return hash_bytes(canonical_bytes(to_json_value(value)))


def to_json_value(value: object) -> object:
    """A8's canonical form of a value, as plain JSON values (dict, list, str, int, float, bool,
    None). A field whose name ends in `_` is written without it."""
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, bytes):
        return base64.b64encode(value).decode("ascii")
    if isinstance(value, UUID):
        return str(value)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        body = {
            field.name.rstrip("_"): to_json_value(getattr(value, field.name))
            for field in dataclasses.fields(value)
        }
        key = getattr(type(value), WRAP_KEY, None)
        return {key: body} if isinstance(key, str) else body
    if isinstance(value, Mapping):
        return {str(k): to_json_value(v) for k, v in value.items()}
    if isinstance(value, set | frozenset):
        items = [to_json_value(item) for item in value]
        return sorted(items, key=canonical_bytes)
    if isinstance(value, Sequence):
        return [to_json_value(item) for item in value]
    raise TypeError(f"no canonical form for {type(value).__name__}")


def canonical_bytes(value: object) -> bytes:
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
