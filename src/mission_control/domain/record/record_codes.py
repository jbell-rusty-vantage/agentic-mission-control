"""Refusals of the two record reads (07 §7.6)."""

from mission_control.domain.engine.compiler.compile_types import CodeEntry

RECORD_CODES = (
    CodeEntry(
        "ADDRESS_INVALID",
        "refusal",
        "Session recorder",
        ("grammar", "entry_address", "not_entry"),
        "fixable",
        False,
        "The address is not an address of the kind this read takes.",
        "Give an address inside the run: list_entries takes a unit, an attempt or a session; "
        "open takes an entry.",
    ),
    CodeEntry(
        "ENTRY_NOT_FOUND",
        "refusal",
        "Session recorder",
        ("no_entry", "no_body"),
        "fixable",
        False,
        "The record holds no entry with a body at that address.",
        "Take an entry's address from list_entries.",
    ),
    CodeEntry(
        "SLICE_OUT_OF_RANGE",
        "refusal",
        "Session recorder",
        (),
        "fixable",
        False,
        "The offset is outside the body.",
        "Give an offset from 0 to the body's size.",
    ),
    CodeEntry(
        "BODY_LOST",
        "refusal",
        "Session recorder",
        (),
        "needs_person",
        False,
        "The body's bytes are missing from storage, or do not match their hash.",
        "Report it to the installation's owner; the blob is marked lost.",
    ),
)
