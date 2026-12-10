"""RFC 8785 canonical JSON and its SHA-256 hash."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping

from mission_control.domain.surface.edge_types import Hash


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
    if count <= point <= 21:
        text = digits + "0" * (point - count)
    elif 0 < point <= 21:
        text = digits[:point] + "." + digits[point:]
    elif -6 < point <= 0:
        text = "0." + "0" * -point + digits
    else:
        power = point - 1
        text = digits[0] + ("." + digits[1:] if count > 1 else "")
        text += "e" + ("+" if power >= 0 else "-") + str(abs(power))
    return sign + text


def _string_text(value: str) -> str:
    out = ['"']
    for char in value:
        if char == '"':
            out.append('\\"')
        elif char == "\\":
            out.append("\\\\")
        elif char == "\b":
            out.append("\\b")
        elif char == "\f":
            out.append("\\f")
        elif char == "\n":
            out.append("\\n")
        elif char == "\r":
            out.append("\\r")
        elif char == "\t":
            out.append("\\t")
        elif ord(char) < 0x20:
            out.append(f"\\u{ord(char):04x}")
        else:
            out.append(char)
    out.append('"')
    return "".join(out)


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
        return str(int(value)) if value.is_integer() and abs(value) < 1e21 else _number_text(value)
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
    """The RFC 8785 canonical JSON of a JSON value, as UTF-8 bytes."""
    return _canonical_text(value).encode("utf-8")


def hash_json(value: object) -> Hash:
    """`sha256:` and the 64 lower-case hex digits of the SHA-256 of a value's canonical JSON."""
    return Hash("sha256:" + hashlib.sha256(canonical_json(value)).hexdigest())
