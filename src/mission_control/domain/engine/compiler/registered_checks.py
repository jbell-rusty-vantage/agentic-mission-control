"""Pass 12, `registered_checks` (03, A1), and A12's `check_forecast`: every registered check of
phase `compile` on the whole resolved graph, and every check of phase `forecast` on the forecast as
data, each in the order (owner, name). A check returning a code outside its own `codes` is a
defect (7.3, invariant 6)."""

from __future__ import annotations

from mission_control.domain.engine.compiler.compile_state import Compilation
from mission_control.domain.engine.compiler.compile_types import (
    CompileResult,
    CompileWorld,
    ForecastFindings,
)
from mission_control.domain.engine.compiler.findings import Findings
from mission_control.domain.engine.compiler.registry.compiler_registries import (
    CompilerRegistries,
)

FORECAST_STEP = 13  # after the compile's passes, in the order of A9


def run_compile_checks(state: Compilation) -> None:
    checks = state.registries.compile_checks()
    if not checks:
        return
    graph = state.resolved_graph()
    for check in checks:
        for draft in check.run(graph, state.world_or_empty()):
            state.add(state.registries.accept(check, draft), step=12)


def run_forecast_checks(
    registries: CompilerRegistries, result: CompileResult, forecast: object, world: CompileWorld
) -> ForecastFindings:
    if result.resolved is None:
        return ForecastFindings((), ())
    findings = Findings()
    for check in registries.forecast_checks():
        for draft in check.run(result.resolved, forecast, world):
            accepted = registries.accept(check, draft)
            findings.add(accepted, step=FORECAST_STEP, as_list=registries.list_of(accepted.code))
    refusals, _, warnings = findings.complete(
        result.resolved.document, registries.terms, lambda _w: (), locked=False
    )
    return ForecastFindings(tuple(refusals), tuple(warnings))
