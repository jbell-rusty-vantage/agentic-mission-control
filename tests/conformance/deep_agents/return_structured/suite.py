"""Qualification cases for return_structured at the installed provider pin."""

import json
from collections import Counter
from importlib.resources import files as package_files
from unittest.mock import patch

import yaml
from tests.conformance.deep_agents.case_sets import check_schema, submit

from mission_control.adapters.providers.deep_agents.kernel.submit import SubmitMiddleware
from mission_control.domain.engine.canonical_json import hash_bytes, write_canonical
from mission_control.domain.engine.compiler.manifest_types import DeclaredFact
from mission_control.domain.launch.launch_types import StandInItem, StandInOutput


async def verify(fixture, first, exercise):
    name = f"structured_{first}"
    schema = StandInItem(
        "schema:probe@1",
        {"type": "object", "properties": {"count": {"type": "integer"}}, "required": ["count"]},
    )
    out = StandInOutput(
        name,
        "structured",
        "application/json",
        True,
        False,
        schema,
        (DeclaredFact("count", "/count", "integer"),),
    )
    native_submit = SubmitMiddleware._submit
    answers = []

    async def repeated(middleware, request, handler):
        answer = await native_submit(middleware, request, handler)
        replay = await native_submit(middleware, request, handler)
        assert answer == replay
        answers.append(answer.content)
        return answer

    with patch.object(SubmitMiddleware, "_submit", repeated):
        submit_spec, rows, _, _ = await exercise(
            "return_structured",
            "refusals_valid_value_and_repeated_call",
            fixture,
            first + 4,
            outputs=(out,),
            replies=[
                submit("undeclared", {}),
                submit(name, {"count": "wrong"}),
                submit(name, {"count": 3}),
            ],
        )
    assert answers[2] == "recorded"
    tools = submit_spec.native.builder.nodes["tools"].runnable.tools_by_name
    schema = tools["submit_output"].args_schema
    reference = package_files("mission_control.domain.search").joinpath(
        "table_data/providers/deep_agents.yaml"
    )
    check_schema(schema, set(yaml.safe_load(reference.read_bytes())["schema_subset"]))
    assert {r["reason"] for r in json.loads(answers[0])} == {"undeclared"}
    assert {r["reason"] for r in json.loads(answers[1])} == {"type", "fact"}
    counts = Counter(r.kind for r in rows)
    assert counts["output_refused"] == 2 and counts["output_submitted"] == 1
    saved = next(r for r in rows if r.kind == "output_submitted")
    assert saved.facts["facts"] == {"count": 3} and saved.body.hash == hash_bytes(
        write_canonical({"count": 3})
    )
