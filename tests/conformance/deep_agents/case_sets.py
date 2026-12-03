"""Drive the seven step-two provider case sets against the scoped PostgreSQL and Blob stores."""

import json
from collections import Counter
from dataclasses import replace
from importlib.resources import files as package_files
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

import yaml
from deepagents.middleware.patch_tool_calls import PatchToolCallsMiddleware
from tests.conformance.deep_agents.cell_evidence import SessionRecording, case_source, verify_cell
from tests.conformance.deep_agents.record_fixture import real_provider

from mission_control.adapters.providers.deep_agents.checkpoint_store import config_for
from mission_control.adapters.providers.deep_agents.kernel.submit import SubmitMiddleware
from mission_control.adapters.providers.deep_agents.scripted_model import ScriptedChatModel
from mission_control.application.ports.provider_port import Composition
from mission_control.domain.engine.canonical_json import hash_bytes, write_canonical
from mission_control.domain.engine.compiler.manifest_types import DeclaredFact
from mission_control.domain.engine.sealed_plan import PlanEntry, PlanSource, SealedPlan
from mission_control.domain.engine.unit_wire import UnitRef
from mission_control.domain.launch.launch_types import StageStandIn, StandInItem, StandInOutput


def tool(name, **args):
    return {"tool_calls": [{"name": name, "args": args}]}


def submit(output, value):
    return tool("submit_output", output=output, value=value, stated={})


def check_schema(schema, allowed):
    assert set(schema) <= allowed
    for name in ("properties", "$defs"):
        for child in schema.get(name, {}).values():
            check_schema(child, allowed)
    for child in schema.get("anyOf", []):
        check_schema(child, allowed)
    for name in ("items", "additionalProperties"):
        if isinstance(schema.get(name), dict):
            check_schema(schema[name], allowed)


async def run_case(
    fixture, session, *, replies, outputs=(), entries=(), model_name="scripted", repair=False
):
    unit = fixture.unit
    model = {
        "kind": "scripted",
        "model_name": model_name,
        "scripts": {"default": {"replies": replies, "when_exhausted": "stop"}},
    }
    cfg = StageStandIn(
        "provider:deep_agents",
        StandInItem("model:default@1", model),
        "Use only the delivered sources.",
        outputs,
    )
    plan = SealedPlan(unit.address, unit.attempt, tuple(entries), hash_bytes(b"conformance plan"))
    spec = await fixture.adapter.materialize(
        cfg, Composition(cfg.instruction, (), None, 20000, plan.hash), None, unit, session
    )
    graph = spec.native
    graph_config = config_for(spec.ref.handle["thread_id"])
    assert await graph.checkpointer.aget_tuple(graph_config) is None
    delivery = await fixture.adapter.deliver(spec, plan)
    ctx = fixture.context(cfg, session)
    ctx.delivery = delivery.document
    result = await fixture.adapter.drive(spec.ref, spec, ctx)
    if repair:
        assert result.end == "complete" and ctx.outputs.owed()
        ctx.repair = ctx.outputs.owed()
        ctx.repair_number = 1
        ctx.driver = (2, 1)
        result = await fixture.adapter.drive(spec.ref, spec, ctx)
        ctx.driver = (2, 2)
        again = await fixture.adapter.drive(spec.ref, spec, ctx)
        assert again.end == "complete" and not ctx.outputs.owed()
    assert result.kind == "ended" and result.end == "complete"
    rows = await fixture.entries(session)
    assert all(r.state == "closed" for r in rows)
    assert len({r.key for r in rows}) == len(rows)
    assert await fixture.adapter.history_gap(spec.ref, ctx.record) == ()
    assert [r.seq for r in rows] == list(range(1, len(rows) + 1))
    blobs = json.loads(await fixture.custody.get(fixture.scope.tenant, delivery.document))
    return spec, rows, blobs, await graph.aget_state(graph_config)


async def run_case_sets(fixture, first, *, record=False):
    cases = {}
    recordings = {}

    async def exercise(cell, name, *args, reference_inputs=None, **kwargs):
        inputs = {"source": case_source("case_sets.py"), "references": reference_inputs, **kwargs}
        cases.setdefault(cell, {}).setdefault(name, inputs)
        if cell in recordings:
            return await run_case(*args, **kwargs)
        recording = SessionRecording()
        with recording.observe():
            result = await run_case(*args, **kwargs)
        recordings[cell] = recording.document(result[1])
        return result

    async def input_entry(binding, data, placement):
        digest = await fixture.custody.put(fixture.scope.tenant, data, "text/plain")
        return PlanEntry(
            binding,
            "from",
            None,
            (
                PlanSource(
                    "inputs.source",
                    None,
                    None,
                    "source",
                    digest,
                    len(data),
                    "text/plain",
                    placement,
                ),
            ),
        )

    for i, (placement, data) in enumerate(
        (
            ("file", b"file content"),
            ("inline", b"inline content"),
            ("inline", b"whole input " * 20000),
            (None, b""),
        )
    ):
        entries = () if placement is None else (await input_entry("topic", data, placement),)
        replies = (
            [tool("read_file", file_path="/inputs/topic/source"), {"text": "read"}]
            if placement == "file"
            else [{"text": "read"}]
        )
        requests = []
        original = ScriptedChatModel._chunks

        def capture(model, messages, requests=requests, original=original):
            requests.append(next(m.text for m in messages if m.type == "human"))
            yield from original(model, messages)

        with patch.object(ScriptedChatModel, "_chunks", capture):
            _input_spec, rows, document, state = await exercise(
                "receive_files",
                ("file_input", "inline_input", "large_inline_input", "no_inputs")[i],
                fixture,
                first + i,
                replies=replies,
                entries=entries,
            )
        text = (
            "File topic: /inputs/topic/source"
            if placement == "file"
            else "Input topic:\n" + data.decode()
            if placement == "inline"
            else "No inputs."
        )
        assert state.values["messages"][0].content == text
        assert requests == [text] * len(replies)
        opening = next(r for r in rows if r.key.startswith("message:mc:opening"))
        assert opening.body.hash == hash_bytes(text.encode())
        if placement is not None:
            assert document["items"][0]["hash"] == hash_bytes(data)
        if placement == "file":
            assert state.values["files"]["/inputs/topic/source"]["content"] == "file content"
            assert any(
                m.type == "tool" and "file content" in str(m.content)
                for m in state.values["messages"]
            )
    from tests.conformance.deep_agents.selected_delivery import verify_selected_delivery

    selection = await verify_selected_delivery(fixture.adapter, fixture.custody, _input_spec)
    cases["receive_files"]["selected_and_absent"] = {
        "source": case_source("selected_delivery.py"),
        "inputs": selection,
    }
    sources = []
    for stage in ("left", "right"):
        entry = await input_entry("children", stage.encode(), "file")
        sources.append(replace(entry.sources[0], unit=f"parent/{stage}", output="report"))
    _, _, collected, state = await exercise(
        "receive_files",
        "collected_files",
        fixture,
        first + 10,
        replies=[{"text": "ok"}],
        entries=(PlanEntry("children", "collect", None, tuple(sources)),),
    )
    for item, stage in zip(collected["items"], ("left", "right"), strict=True):
        path = f"/inputs/children/{stage}/report"
        assert item["path"] == path
        assert state.values["files"][path]["content"] == stage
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
    name = f"file_{first}"
    out = StandInOutput(name, "file", "application/octet-stream", False, False, None, ())
    spec, rows, _, _ = await exercise(
        "return_files",
        "write_submit_and_collect",
        fixture,
        first + 5,
        outputs=(out,),
        replies=[
            tool("write_file", file_path="/report", content="artifact"),
            submit(name, "/report"),
        ],
    )
    files = await fixture.adapter.collect(spec.ref)
    assert [(f.path, f.hash) for f in files] == [("/report", hash_bytes(b"artifact"))]
    saved = next(r for r in rows if r.kind == "output_submitted")
    assert await fixture.custody.get(fixture.scope.tenant, saved.body.hash) == b"artifact"
    name = f"repair_{first}"
    out = StandInOutput(name, "text", "text/plain", True, False, None, ())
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
    assert [p.part for p in spec.placements if p.where == "tools"] == [
        "tool:" + n
        for n in [
            "ls",
            "read_file",
            "write_file",
            "edit_file",
            "delete",
            "glob",
            "grep",
            "submit_output",
        ]
    ]
    from tests.conformance.deep_agents.instruction_channel import verify_instruction
    from tests.conformance.deep_agents.session_log import verify_session_log_and_usage

    async def instruction_case(name, *args, **kwargs):
        return await exercise("instruction_channel", name, *args, **kwargs)

    attempts = await verify_instruction(fixture, first + 7, instruction_case, tool)
    cases["instruction_channel"]["two_attempts"] = {
        "source": case_source("instruction_channel.py"),
        "inputs": attempts,
    }
    recording = SessionRecording()
    with recording.observe():
        rows, script = await verify_session_log_and_usage(fixture, first + 60)
    for cell, name, replay in (
        ("usage_reported", "cache_and_token_usage", False),
        ("session_log", "parts_batches_steps_and_replay", True),
    ):
        cases[cell] = {
            name: {
                "source": case_source("session_log.py"),
                **script,
                "duplicate": "checkpoints",
                "compare_recorded_entries": replay,
            }
        }
        recordings[cell] = recording.document(rows)
    for cell, inputs in cases.items():
        verify_cell(cell, inputs, recordings[cell], record=record)
    return list(cases)


async def run_existing(run_id, first, *, record=False):
    import asyncio

    import yaml
    from tests.acceptance.test_01_architecture import read_env

    env = read_env()
    tenant = yaml.safe_load(await asyncio.to_thread(Path(env["MC_INSTALLATION_FILE"]).read_bytes))[
        "tenant"
    ]
    unit = UnitRef(UUID(tenant["id"]), tenant["application"], UUID(run_id), "scan", 1)
    async with real_provider(env, unit) as fixture:
        return await run_case_sets(fixture, first, record=record)


if __name__ == "__main__":
    import asyncio
    import sys

    print(
        asyncio.run(run_existing(sys.argv[1], int(sys.argv[2]), record="--record" in sys.argv[3:]))
    )
