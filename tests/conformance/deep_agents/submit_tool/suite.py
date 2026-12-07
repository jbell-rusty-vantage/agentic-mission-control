"""Qualification cases for submit_tool at the installed provider pin."""

from unittest.mock import patch

from deepagents.middleware.patch_tool_calls import PatchToolCallsMiddleware
from tests.conformance.deep_agents.case_sets import submit

from mission_control.domain.agents.agent_configuration import ConfigOutput
from mission_control.domain.engine.canonical_json import hash_canonical


async def verify(fixture, first, exercise):
    name = f"repair_{first}"
    out = ConfigOutput(name, "text", "text/plain", True, False, None, ())
    patch_calls = []
    patch_calls_native = PatchToolCallsMiddleware.before_agent

    def patcher(middleware, state, runtime):
        action = patch_calls_native(middleware, state, runtime)
        patch_calls.append((state["messages"][-1].id, action))
        return action

    with patch.object(PatchToolCallsMiddleware, "before_agent", patcher):
        spec, rows, _, state = await exercise(
            "submit_tool",
            "repair_repeat_and_tool_order",
            fixture,
            first + 6,
            outputs=(out,),
            repair=True,
            replies=[{"text": "not yet"}, submit(name, "recorded")],
        )
    assert patch_calls == [(f"mc:opening:1:{first + 6}", None), ("mc:repair:1:1", None)]
    assert sum(m.id == "mc:repair:1:1" for m in state.values["messages"]) == 1
    assert max(r.seq for r in rows if r.kind == "model_call") < next(
        r.seq for r in rows if r.kind == "output_submitted"
    )
    ordered_names = [
        "ls",
        "read_file",
        "write_file",
        "edit_file",
        "delete",
        "glob",
        "grep",
        "submit_output",
    ]
    definitions = spec.native.builder.nodes["tools"].runnable.tools_by_name
    ordered = []
    for name in ordered_names:
        schema = definitions[name].tool_call_schema
        if not isinstance(schema, dict):
            schema = schema.model_json_schema()
        ordered.append([name, hash_canonical(schema)])
    assert [(p.part, p.hash) for p in spec.placements if p.where == "tools"] == [
        ("tool:" + name, digest) for name, digest in ordered
    ]
    assert spec.tools_hash == hash_canonical(ordered)
    assert all(r.facts["tools_hash"] == spec.tools_hash for r in rows if r.kind == "model_call")
    return {"ordered_tool_digests": ordered, "tools_hash": spec.tools_hash}
