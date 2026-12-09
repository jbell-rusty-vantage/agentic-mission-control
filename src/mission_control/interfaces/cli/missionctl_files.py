"""The files `missionctl` reads: a document's bytes, and a secret field's text (10, 7.12).

A secret field is read from a file, or from standard input for `-`, never from an argument, and is
never echoed; its one trailing line end is dropped.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Literal, overload

from mission_control.application.edge.edge_codes import request_invalid
from mission_control.domain.engine.compiler.findings import Refusal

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
