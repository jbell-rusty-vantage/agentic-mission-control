"""Bound the fields written to an act's audit row (04, 7.4)."""

from collections.abc import Mapping

from mission_control.domain.engine.canonical_json import hash_bytes, write_canonical
from mission_control.domain.surface.edge_types import JsonValue

_MASK_WORDS = frozenset(("token", "secret", "password", "credential", "key"))
MAX_AUDIT_FIELD_BYTES = 4096

# These are the private fields of a prepared ticket while its original callers remain.
PRIVATE_TICKET_FIELDS = frozenset(
    (
        "initial_goal",
        "frozen_run_request",
        "semantic_binding_plan",
        "runtime_run_plan",
        "runtime_unavailable_surfaces",
    )
)


def _digest(data: bytes) -> dict[str, JsonValue]:
    return {"bytes": len(data), "hash": hash_bytes(data)}


def mask_inputs(
    fields: Mapping[str, JsonValue], document_field: str | None, document: bytes | None
) -> Mapping[str, JsonValue]:
    masked: dict[str, JsonValue] = {}
    for name, value in fields.items():
        if name == document_field and document is not None:
            masked[name] = _digest(document)
        elif _MASK_WORDS.intersection(name.lower().split("_")):
            masked[name] = "<masked>"
        else:
            data = write_canonical(value)
            masked[name] = _digest(data) if len(data) > MAX_AUDIT_FIELD_BYTES else value
    return masked
