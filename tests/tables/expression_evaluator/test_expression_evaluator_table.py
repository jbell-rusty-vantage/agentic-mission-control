"""The one runner of the Expression evaluator's table of cases (specification 03, section 18.4).

Each case is one file of `cases/`, named for the behaviour it earns, with its `call` and inputs and
then what is expected, read by the compiler's YAML 1.2 reader. The runner never computes an
expected value; what it sees has exactly the keys the case expects (a `result` is never taken for
a `raises`), each cut to the fields the case gives.

- `compile`: `text` and `facts` (a fact's name to its type: the `FactTypes` of the place). It
  expects `program`, the fields of the `CelProgram` the case gives (`checked` as UTF-8 text, the
  golden bytes of A7; `reads`; `nodes`; `depth`), or `error`, the fields of the `ExpressionError`
  the case gives (`code`, `reason`, and where given `message`, `offset` and `name`).
- `eval`: `text` and `facts`, compiled first, which must give a program; then `values`, the facts
  given to `eval` (a missing one is unknown). It expects `result` (true, false or null, unknown),
  or `raises`, the name of the exception `eval` raises.
- `functions`: it expects `names`, the names `functions()` lists, in order.
- `pin`: it expects `pin`: the library's name and version the evaluator writes into `checked`,
  and `locked`, the version `uv.lock` pins for that name (02, 7.6: a move of the pin is seen).
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

import pytest
from tests.tables.compiler.test_compiler_table import read_yaml

from mission_control.domain.engine.expressions import (
    CEL_LIBRARY,
    CEL_LIBRARY_VERSION,
    CelExpressionEvaluator,
    CelProgram,
    ExpressionError,
    FactName,
    FactTypes,
)

ROOT = Path(__file__).resolve().parents[3]
CASES = Path(__file__).resolve().parent / "cases"
EVALUATOR = CelExpressionEvaluator()

Case = dict[str, Any]


def list_cases() -> list[Any]:
    found = []
    for path in sorted(CASES.glob("*.yaml")):
        case = read_yaml(path.read_bytes())
        found.append(pytest.param(case, id=f"{case['call']}:{path.stem}"))
    return found


def compile_case(case: Case) -> CelProgram | ExpressionError:
    facts = {FactName(name): fact_type for name, fact_type in (case.get("facts") or {}).items()}
    return EVALUATOR.compile(case["text"], FactTypes(facts))


def describe_program(program: CelProgram) -> dict[str, Any]:
    return {
        "checked": program.checked.decode("utf-8"),
        "reads": list(program.reads),
        "nodes": program.nodes,
        "depth": program.depth,
    }


def describe_error(error: ExpressionError) -> dict[str, Any]:
    return {
        "code": error.code,
        "reason": error.reason,
        "message": error.message,
        "offset": error.offset,
        "name": error.name,
    }


def run_compile(case: Case) -> dict[str, Any]:
    outcome = compile_case(case)
    if isinstance(outcome, ExpressionError):
        return {"error": describe_error(outcome)}
    return {"program": describe_program(outcome)}


def run_eval(case: Case) -> dict[str, Any]:
    program = compile_case(case)
    assert isinstance(program, CelProgram), f"the case's text does not compile: {program}"
    values = {FactName(name): value for name, value in (case.get("values") or {}).items()}
    try:
        return {"result": EVALUATOR.eval(program, values)}
    except Exception as raised:  # the case names the exception it expects
        return {"raises": type(raised).__name__}


def run_functions(case: Case) -> dict[str, Any]:
    return {"names": [function.name for function in EVALUATOR.functions()]}


def run_pin(case: Case) -> dict[str, Any]:
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    locked = [p["version"] for p in lock["package"] if p["name"] == CEL_LIBRARY]
    return {"pin": {"name": CEL_LIBRARY, "version": CEL_LIBRARY_VERSION}, "locked": locked}


RUNNERS = {"compile": run_compile, "eval": run_eval, "functions": run_functions, "pin": run_pin}
EXPECTED = ("program", "error", "result", "raises", "names", "pin", "locked")


def cut_to_case(expected: Any, seen: Any) -> Any:
    """The seen value cut to the fields the case gives."""
    if isinstance(expected, dict) and isinstance(seen, dict):
        return {key: cut_to_case(expected[key], seen.get(key)) for key in expected}
    return seen


@pytest.mark.parametrize("case", list_cases())
def test_case(case: Case) -> None:
    seen = RUNNERS[case["call"]](case)
    expected = {key: case[key] for key in EXPECTED if key in case}
    assert set(seen) == set(expected), f"the case expects {sorted(expected)}, seen {seen}"
    assert cut_to_case(expected, seen) == expected
