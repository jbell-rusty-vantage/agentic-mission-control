"""The texts several passes give one refusal, each written once (7.3: findings that share a code, a
reason and a pointer merge, so their texts must be one). Pure."""

from __future__ import annotations

from collections.abc import Sequence

from mission_control.domain.engine.compiler.compile_types import Address
from mission_control.domain.engine.compiler.findings import DraftFinding, Remedy, make_draft
from mission_control.domain.engine.compiler.manifest_types import JsonPointer, read_key

LOOSENED_WHY = "A contract may tighten a profile, never loosen it."
FACT_UNIQUE_WHY = "A fact is read as `<stage key>.<fact>`, so its name is unique in its stage."
RENAME_TEXT = "Rename one of them."
UNSTABLE_TEXT = "A line on the launch plan; a launch policy may refuse it."


def excerpt(text: str) -> str:
    """Render a user-supplied value without consuming the finding's whole reply budget."""
    if len(text) <= 120:
        return text
    return f"{text[:96]}… ({len(text)} characters)"


def write_fact_twice(name: str, first: str, second: str, where: str) -> DraftFinding:
    """KEY_DUPLICATE, `fact`: two outputs of one stage declare one fact, whether the author wrote
    both (pass 4) or a profile gave one (pass 9; A4 step 4)."""
    what = f"The fact `{name}` is declared by the outputs `{first}` and `{second}` of one stage."
    return make_draft("KEY_DUPLICATE", "fact", where, what, FACT_UNIQUE_WHY, RENAME_TEXT)


def write_fit_remedy(stage_where: JsonPointer, stage: Address) -> str:
    """The remedy of a stage that its provider's cells refuse: run `fit` on the stage, at its own
    pointer (5.9)."""
    return (
        f"Run `fit {stage_where}` to see which providers pass, or run `{read_key(stage)}` on "
        "one of them."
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
