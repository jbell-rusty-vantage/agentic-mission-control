"""Run ledger refusal codes."""

from mission_control.domain.engine.compiler.compile_types import CodeEntry

RUN_NOT_FOUND = CodeEntry(
    code="RUN_NOT_FOUND",
    list="refusal",
    owner="Run ledger",
    reasons=(),
    kind="fixable",
    retry_safe=False,
    meaning="No run with that id exists for this tenant.",
    what_to_change="Use a run id from this tenant's runs.",
)
