"""Serialize and hash canonical JSON.

Registry contracts, snapshots and renderers use this module for byte comparison and
stable hashes. It uses the standard library for SHA-256 and edge types for the hash.

Spec: 01, 5.6 and RFC 8785.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping

from mission_control.domain.surface.edge_types import Hash

# ECMAScript uses fixed notation in this decimal exponent range (RFC 8785).
_FIXED_POINT_MAX = 21
_FIXED_POINT_MIN = -6
_FIXED_POINT_LIMIT = 1e21
# JSON strings must escape ASCII control characters.
_CONTROL_LIMIT = 0x20


def _number_text(value: float) -> str:
    """A number as ECMAScript writes it (RFC 8785, 3.2.2.3): the shortest digits that read back."""
    if value != value or value in (float("inf"), float("-inf")):
        raise ValueError("canonical JSON has no NaN or infinity")
    if value == 0:
        return "0"
    sign = "-" if value < 0 else ""
    mantissa, _, exponent = repr(abs(value)).partition("e")
    whole, _, fraction = mantissa.partition(".")
    digits = whole + fraction
    point = len(whole) + (int(exponent) if exponent else 0)
    leading = len(digits) - len(digits.lstrip("0"))
    digits, point = digits[leading:].rstrip("0"), point - leading
    count = len(digits)
    if count <= point <= _FIXED_POINT_MAX:
        text = digits + "0" * (point - count)
    elif 0 < point <= _FIXED_POINT_MAX:
        text = digits[:point] + "." + digits[point:]
    elif _FIXED_POINT_MIN < point <= 0:
        text = "0." + "0" * -point + digits
    else:
        power = point - 1
        text = digits[0] + ("." + digits[1:] if count > 1 else "")
        text += "e" + ("+" if power >= 0 else "-") + str(abs(power))
    return sign + text


def _string_text(value: str) -> str:
    parts = ['"']
    for char in value:
        if char == '"':
            parts.append('\\"')
        elif char == "\\":
            parts.append("\\\\")
        elif char == "\b":
            parts.append("\\b")
        elif char == "\f":
            parts.append("\\f")
        elif char == "\n":
            parts.append("\\n")
        elif char == "\r":
            parts.append("\\r")
        elif char == "\t":
            parts.append("\\t")
        elif ord(char) < _CONTROL_LIMIT:
            parts.append(f"\\u{ord(char):04x}")
        else:
            parts.append(char)
    parts.append('"')
    return "".join(parts)


def _canonical_text(value: object) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return (
            str(int(value))
            if value.is_integer() and abs(value) < _FIXED_POINT_LIMIT
            else _number_text(value)
        )
    if isinstance(value, str):
        return _string_text(value)
    if isinstance(value, list | tuple):
        return "[" + ",".join(_canonical_text(item) for item in value) + "]"
    if isinstance(value, Mapping):
        keys = list(value)
        if any(not isinstance(key, str) for key in keys):
            raise ValueError("canonical JSON keys are strings")
        ordered = sorted(keys, key=lambda key: key.encode("utf-16-be"))
        members = (_string_text(key) + ":" + _canonical_text(value[key]) for key in ordered)
        return "{" + ",".join(members) + "}"
    raise ValueError(f"canonical JSON has no value of type {type(value).__name__}")


def canonical_json(value: object) -> bytes:
    """Serialize a JSON value in canonical UTF-8 form.

    Args:
        value: A JSON value. Tuples and mapping implementations are also accepted.

    Returns:
        The canonical bytes.

    Raises:
        ValueError: The value cannot be represented in canonical JSON.
    """
    return _canonical_text(value).encode("utf-8")


def hash_json(value: object) -> Hash:
    """Hash the canonical bytes of a JSON value.

    Args:
        value: The JSON value to hash.

    Returns:
        A sha256-prefixed hash with lowercase hexadecimal digits.

    Raises:
        ValueError: The value cannot be represented in canonical JSON.
    """
    return Hash("sha256:" + hashlib.sha256(canonical_json(value)).hexdigest())
