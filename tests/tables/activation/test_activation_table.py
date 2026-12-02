"""Cases for all six tables of Activation (05 A3), using the shipped CEL evaluator."""

import json
from dataclasses import asdict, replace
from pathlib import Path

import pytest

from mission_control.domain.engine.canonical_json import decode_value, encode_value
from mission_control.domain.engine.compiler.compile_types import (
    Edge,
    GraphBinding,
    GraphIR,
    GraphRoute,
)
from mission_control.domain.engine.compiler.manifest_types import JoinRule
from mission_control.domain.engine.engine_errors import NotBuilt
from mission_control.domain.engine.expressions import CelExpressionEvaluator, CelProgram, FactTypes
from mission_control.domain.engine.scheduler.activation import (
    Incoming,
    bind,
    classify,
    decide_routes,
    evaluate,
)
from mission_control.domain.engine.scheduler.state import AcceptedHeadView, UnitView

HERE = Path(__file__).resolve().parent
CASES = sorted((HERE / "cases").glob("*/*.json"))
GRAPH_PATH = HERE.parent / "scheduler" / "graphs" / "f0.json"


@pytest.fixture(scope="module")
def graph():
    return decode_value(GraphIR, json.loads(GRAPH_PATH.read_bytes()))


def program(text, evaluator, types):
    if text is None:
        return None
    value = evaluator.compile(text, FactTypes(types))
    assert isinstance(value, CelProgram), value
    return value


def unit(address, status, held=False):
    return UnitView(
        address,
        address,
        "agent",
        status,
        held,
        1,
        None,
        None,
        None,
        None,
        None,
        False,
        False,
        False,
        False,
        None,
    )


def incoming(row):
    address, klass, required, *routes = row
    return Incoming(
        address, klass, required, tuple(r[0] for r in routes), tuple(r[1] for r in routes)
    )


def binding(row):
    name, form, required, sources = row
    return GraphBinding(name, form, sources, None, required, tuple(None for _ in sources))


@pytest.mark.parametrize("path", CASES, ids=lambda p: f"{p.parent.name}/{p.stem}")
def test_activation_table(path, graph):
    case = json.loads(path.read_bytes())
    given = case["given"]
    evaluator = CelExpressionEvaluator()
    inputs = tuple(binding(b) for b in given.get("bindings", []))
    stage = graph.stages["scan"]
    if path.parent.name == "classes":
        upstream = replace(
            stage,
            address="u",
            on_reject=given.get("reject"),
            on_fail=given.get("fail"),
            routes=(GraphRoute("exclusive", (), ("consumer",)),) if given.get("route") else (),
        )
        consumer = replace(
            stage,
            address="consumer",
            bindings=inputs,
            incoming=tuple(Edge(kind, "u", "consumer", "") for kind in given["edges"]),
        )
        result = classify(
            consumer,
            replace(graph, stages={"u": upstream, "consumer": consumer}),
            {"u": unit("u", given["status"], given.get("held", False))},
            {("u", "consumer", form): v for form, v in given.get("outcomes", {}).items()},
        )
        assert [asdict(x) for x in result] == [
            {
                **case["expected"],
                "route_forms": tuple(case["expected"]["route_forms"]),
                "outcomes": tuple(case["expected"]["outcomes"]),
            }
        ]
        if "all_settled" in case:
            active = evaluate("all_settled", result, {}, None, (), {}, evaluator)
            assert encode_value(active) == case["all_settled"]
        return
    facts = given.get("facts", {})
    types = given.get("types", {})
    if path.parent.name == "routes":
        routes = tuple(
            GraphRoute(
                route["mode"],
                tuple(
                    (program(text, evaluator, types), targets)
                    for text, targets in route["branches"]
                ),
                route["else"],
            )
            for route in given["routes"]
        )
        upstream = replace(
            stage,
            address="u",
            routes=routes,
            on_reject=given.get("reject"),
            on_fail=given.get("fail"),
        )
        result = decide_routes(
            upstream, unit("u", given["status"], given.get("held", False)), facts, evaluator
        )
        assert encode_value(result) == case["expected"]
        return
    edges = tuple(incoming(row) for row in given.get("incoming", ()))
    heads = {
        (a, o): AcceptedHeadView(a, o, "sha256:" + "1" * 64, 42, "text/plain")
        for a, o in given.get("heads", ())
    }
    rule = decode_value(JoinRule, given.get("join", "all_settled"))
    when = program(given.get("when"), evaluator, types)
    if case.get("error"):
        with pytest.raises(NotBuilt) as raised:
            evaluate(rule, edges, facts, when, inputs, heads, evaluator)
        assert raised.value.args == (case["error"],)
        return
    result = evaluate(rule, edges, facts, when, inputs, heads, evaluator)
    assert encode_value(result) == case["expected"]
    if "bound" in case:
        outcome, bound = bind(inputs, edges, heads)
        assert encode_value(bound) == case["bound"]
        assert outcome.result == case["binding_result"]
