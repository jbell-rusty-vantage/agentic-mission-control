"""The files `missionctl` reads: a document's bytes, and a secret field's text (10, 7.12).

A secret field is read from a file, or from standard input for `-`, never from an argument, and is
never echoed; its one trailing line end is dropped.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Literal, overload

from mission_control.application.edge.edge_codes import request_invalid
from mission_control.domain.engine.compiler.findings import Refusal
from mission_control.domain.surface.edge_types import JsonValue

LINE_ENDS = ("\n", "\r")


class Refused(Exception):
    """A refusal `missionctl` builds itself: printed as the envelope, with its exit."""

    def __init__(self, refusal: Refusal) -> None:
        super().__init__(refusal.why)
        self.refusal = refusal


@overload
def read_file(path: str, name: str, *, secret: Literal[True]) -> str: ...
@overload
def read_file(path: str, name: str, *, secret: Literal[False] = False) -> bytes: ...
def read_file(path: str, name: str, *, secret: bool = False) -> str | bytes:
    try:
        data = sys.stdin.buffer.read() if path == "-" else Path(path).read_bytes()
        if not secret:
            return data
        text = data.decode("utf-8")
        for end in LINE_ENDS:
            text = text.removesuffix(end)
        return text
    except (OSError, UnicodeDecodeError):
        raise Refused(request_invalid(name, "document_unreadable", path=path)) from None


def list_items(
    value: str, schema: JsonValue, convert: Callable[[str, JsonValue], JsonValue]
) -> list[JsonValue]:
    """One repeated list flag's values: a JSON list given at once (`--families '["workflow"]'`)
    or one item, converted as the list's item schema asks; a nullable list (`anyOf` with null) is
    read as its list (2026-12-10: `find --families` took no value)."""
    if isinstance(schema, dict) and isinstance(schema.get("anyOf"), list):
        variants = schema["anyOf"]
        assert isinstance(variants, list)
        schema = next(
            (v for v in variants if isinstance(v, dict) and v.get("type") == "array"), schema
        )
    item = schema.get("items") if isinstance(schema, dict) else None
    if value.startswith("["):
        try:
            given = json.loads(value)
        except ValueError:
            given = None
        if isinstance(given, list):
            return given
    return [convert(value, item)]
