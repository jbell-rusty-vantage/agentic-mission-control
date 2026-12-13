"""Describe requested locations within one delivered JSON input, without copying its contents."""

import json
from collections.abc import Sequence
from typing import Any

from jsonpointer import JsonPointerException, resolve_pointer

from mission_control.application.ports.provider_port import ProviderRefused

MAX_INDEX_BYTES = 2 * 1024 * 1024


def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("ambiguous object")
    return fields


def _invalid(_: str) -> None:
    raise ValueError("invalid JSON number")


def describe_sections(raw: bytes, sections: Sequence[str]) -> list[dict[str, object]]:
    if len(raw) > MAX_INDEX_BYTES:
        raise ProviderRefused("INPUT_SECTION_INVALID", "size")
    try:
        doc = json.loads(raw.decode("utf-8"), object_pairs_hook=_object, parse_constant=_invalid)
    except (ValueError, RecursionError) as error:
        raise ProviderRefused("INPUT_SECTION_INVALID", "json") from error
    result: list[dict[str, object]] = []
    for i, pointer in enumerate(sections):
        try:
            value = resolve_pointer(doc, pointer)
        except (JsonPointerException, TypeError, ValueError, IndexError) as error:
            raise ProviderRefused("INPUT_SECTION_INVALID", f"missing_{i + 1}") from error
        if not isinstance(value, (list, dict)):
            raise ProviderRefused("INPUT_SECTION_INVALID", f"shape_{i + 1}")
        result.append(
            {
                "pointer": pointer,
                "kind": "object" if isinstance(value, dict) else "array",
                "count": len(value),
            }
        )
    return result


def section_guide(binding: str, sections: list[dict[str, Any]]) -> str:
    descriptions = [
        f"{json.dumps(s['pointer'])} ({s['kind']}, {s['count']} members)" for s in sections
    ]
    return (
        f"Inside {binding}, use these JSON pointers after opening the document: "
        + ", ".join(descriptions)
        + ". Look up identifiers as keys within this same document. "
        "Do not turn keys, IDs or pointers into file paths."
    )
