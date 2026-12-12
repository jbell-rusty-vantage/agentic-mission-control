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
        "Give an address inside the run, as list_units names it: a unit `research`, an attempt "
        "`research/attempt:1`, a session `research/attempt:1/session:1` for run_entries; an "
        "entry `research/attempt:1/session:1/entry:4` for run_entry.",
    ),
    CodeEntry(
        "ENTRY_NOT_FOUND",
        "refusal",
        "Session recorder",
        ("no_entry", "no_body"),
        "fixable",
        False,
        "The record holds no entry you may read at that address: none was written there yet, "
        "or your credential may not read this run's record.",
        "For run_entries, give a unit, attempt or session address from run_units (or none, "
        "for the whole run); for run_entry, an entry address that run_entries returned.",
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
