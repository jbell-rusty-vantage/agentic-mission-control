"""The texts several passes give one refusal, each written once (7.3: findings that share a code, a
reason and a pointer merge, so their texts must be one). Pure."""

from __future__ import annotations

from collections.abc import Sequence

from mission_control.domain.engine.compiler.findings import DraftFinding, Remedy
from mission_control.domain.engine.compiler.manifest_types import JsonPointer, key_of

LOOSENED_WHY = "A contract may tighten a profile, never loosen it."
FACT_UNIQUE_WHY = "A fact is read as `<stage key>.<fact>`, so its name is unique in its stage."
UNSTABLE_TEXT = "A line on the launch plan; a launch policy may refuse it."
STAGES_MARKER = "/stages/"


def find_stage_pointer(where: str, stage: str) -> str:
    """The stage's own pointer, read off a pointer under it (its `environment/provider`, or the
    stage itself); else the top container's pointer of the stage's key."""
    index = where.rfind(STAGES_MARKER)
    if index >= 0:
        tail = where[index + len(STAGES_MARKER) :].split("/", 1)[0]
        return where[: index + len(STAGES_MARKER)] + tail
    return f"/workflow/stages/{key_of(stage)}"


def write_fit_remedy(where: str, stage: str) -> str:
    """The remedy of a stage that its provider's cells refuse: run `fit` on it (5.9)."""
    key = key_of(stage)
    return (
        f"Run `fit {find_stage_pointer(where, stage)}` to see which providers pass, or run `{key}` "
        "on one of them."
    )


def write_outside_dialect(
    schema_ref: str, outside: Sequence[tuple[str, str]], where: JsonPointer
) -> DraftFinding:
    """SCHEMA_OUTSIDE_DIALECT, naming every keyword outside the dialect and its pointer inside the
    schema document (5.7)."""
    listed = ", ".join(f"`{keyword}` at `{pointer}`" for keyword, pointer in outside)
    return DraftFinding(
        "SCHEMA_OUTSIDE_DIALECT",
        None,
        where,
        f"The schema `{schema_ref}` uses {listed}, outside the dialect.",
        "A keyword outside the dialect is refused by name at compile, never guessed at.",
        Remedy("Write the schema inside the dialect of section 5.7."),
    )
