"""The one runner of the Expression evaluator's table of cases (specification 03, section 18.4).

Each case is one file of `cases/`, named for the behaviour it earns, with its `call` and inputs and
then what is expected. The runner never computes an expected value.

- `compile`: `text` and `facts` (a fact's name to its type: the `FactTypes` of the place). It
  expects `program`, the fields of the `CelProgram` the case gives (`checked` as UTF-8 text, the
  golden bytes of A7; `reads`; `nodes`; `depth`), or `error`, the fields of the `ExpressionError`
  the case gives (`code`, `reason`, and where given `message` and `offset`).
- `eval`: `text` and `facts`, compiled first, which must give a program; then `values`, the facts
  given to `eval` (a missing one is unknown). It expects `result`: true, false or null (unknown).
- `functions`: it expects `names`, the names `functions()` lists, in order.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from mission_control.domain.engine.expressions import (
    CelExpressionEvaluator,
    CelProgram,
    ExpressionError,
    FactName,
    FactTypes,
)

CASES = Path(__file__).resolve().parent / "cases"
EVALUATOR = CelExpressionEvaluator()

Case = dict[str, Any]


def list_cases() -> list[Any]:
    found = []
    for path in sorted(CASES.glob("*.yaml")):
        case = yaml.safe_load(path.read_text(encoding="utf-8"))
        found.append(pytest.param(case, id=f"{case['call']}:{path.stem}"))
    return found


def compile_case(case: Case) -> CelProgram | ExpressionError:
    facts = {FactName(name): fact_type for name, fact_type in (case.get("facts") or {}).items()}
    return EVALUATOR.compile(case["text"], FactTypes(facts))


def seen_program(program: CelProgram) -> dict[str, Any]:
    return {
        "checked": program.checked.decode("utf-8"),
        "reads": list(program.reads),
        "nodes": program.nodes,
        "depth": program.depth,
    }


def seen_error(error: ExpressionError) -> dict[str, Any]:
    return {
        "code": error.code,
        "reason": error.reason,
        "message": error.message,
        "offset": error.offset,
    }


def run_compile(case: Case) -> dict[str, Any]:
    outcome = compile_case(case)
    if isinstance(outcome, ExpressionError):
        return {"error": seen_error(outcome)}
    return {"program": seen_program(outcome)}


def run_eval(case: Case) -> dict[str, Any]:
    program = compile_case(case)
    assert isinstance(program, CelProgram), f"the case's text does not compile: {program}"
    values = {FactName(name): value for name, value in (case.get("values") or {}).items()}
    return {"result": EVALUATOR.eval(program, values)}


def run_functions(case: Case) -> dict[str, Any]:
    return {"names": [function.name for function in EVALUATOR.functions()]}


RUNNERS = {"compile": run_compile, "eval": run_eval, "functions": run_functions}


def given(expected: Any, seen: Any) -> Any:
    """The seen value cut to the fields the case gives."""
    if isinstance(expected, dict) and isinstance(seen, dict):
        return {key: given(expected[key], seen.get(key)) for key in expected}
    return seen


@pytest.mark.parametrize("case", list_cases())
def test_case(case: Case) -> None:
    seen = RUNNERS[case["call"]](case)
    expected = {key: case[key] for key in ("program", "error", "result", "names") if key in case}
    assert given(expected, seen) == expected
