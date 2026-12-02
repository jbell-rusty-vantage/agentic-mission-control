"""05 §18.4's transfer plans. The expected entries and their canonical digests live in each case."""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from mission_control.domain.engine.canonical_json import decode_value, encode_value, hash_canonical
from mission_control.domain.engine.compiler.compile_types import GraphBinding, GraphIR
from mission_control.domain.engine.engine_errors import PlanError
from mission_control.domain.engine.scheduler.activation import Incoming
from mission_control.domain.engine.scheduler.decisions import Admit
from mission_control.domain.engine.scheduler.state import AcceptedHeadView
from mission_control.domain.engine.sealed_plan import InputRef, seal_plan

HERE = Path(__file__).resolve().parent


@pytest.fixture(scope="module")
def stage():
    graph_file = HERE.parent / "scheduler" / "graphs" / "f0.json"
    return decode_value(GraphIR, json.loads(graph_file.read_bytes())).stages["summarize"]


@pytest.mark.parametrize(
    "path", sorted((HERE / "cases").glob("*/*.json")), ids=lambda p: f"{p.parent.name}/{p.stem}"
)
def test_sealed_plan_table(path, stage):
    case = json.loads(path.read_bytes())
    given = case["given"]
    if "compiled_binding" in given:
        graph_name, address, name = given["compiled_binding"]
        graph_path = HERE.parent / "scheduler" / "graphs" / graph_name
        stage = decode_value(GraphIR, json.loads(graph_path.read_bytes())).stages[address]
        bindings = tuple(binding for binding in stage.bindings if binding.name == name)
        assert len(bindings) == 1
    else:
        bindings = tuple(GraphBinding(**row) for row in given["bindings"])
    incoming = tuple(
        Incoming(address, klass, False, (), (), status)
        for address, klass, status in given["incoming"]
    )
    heads = {(row["address"], row["output"]): AcceptedHeadView(**row) for row in given["heads"]}
    inputs = {row["name"]: InputRef(**row) for row in given["inputs"]}
    admit = Admit(stage.address, 1, 1, "agent")
    stage = replace(stage, bindings=bindings)
    if "error" in case:
        with pytest.raises(PlanError) as raised:
            seal_plan(stage, admit, incoming, heads, inputs)
        assert raised.value.args == (case["error"],)
    else:
        plan = seal_plan(stage, admit, incoming, heads, inputs)
        assert encode_value(plan) == case["expected"]
        if "plan_bytes" in given:
            # These are the stored source dictionaries themselves, before dataclass construction.
            recorded = given["plan_bytes"]
            assert recorded == {k: v for k, v in case["expected"].items() if k != "hash"}
            assert list(recorded["entries"][0]["sources"][0]) != list(
                case["expected"]["entries"][0]["sources"][0]
            )
            assert hash_canonical(recorded) == plan.hash
