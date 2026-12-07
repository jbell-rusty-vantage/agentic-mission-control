"""Drive the seven step-two provider case sets against the scoped PostgreSQL and Blob stores."""

import json
from unittest.mock import patch

from tests.conformance.agent_configuration import catalog_item, worker_config
from tests.conformance.deep_agents.cell_evidence import SessionRecording, case_source, verify_cell

from mission_control.adapters.providers.deep_agents.checkpoint_store import config_for
from mission_control.application.ports.provider_port import Composition
from mission_control.domain.agents.agent_configuration import standing_text
from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control.domain.engine.sealed_plan import PlanEntry, PlanSource, SealedPlan


def tool(name, **args):
    return {"tool_calls": [{"name": name, "args": args}]}


def submit(output, value):
    return tool("submit_output", output=output, value=value, stated={})


async def input_entry(fixture, binding, data, placement):
    digest = await fixture.custody.put(fixture.scope.tenant, data, "text/plain")
    source = PlanSource(
        "inputs.source", None, None, "source", digest, len(data), "text/plain", placement
    )
    return PlanEntry(binding, "from", None, (source,))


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
    cfg = worker_config(
        "provider:deep_agents",
        catalog_item("model:default@1", model),
        "Use only the delivered sources.",
        outputs,
    )
    plan = SealedPlan(unit.address, unit.attempt, tuple(entries), hash_bytes(b"conformance plan"))
    spec = await fixture.adapter.materialize(
        cfg, Composition(standing_text(cfg), (), None, 20000, plan.hash), None, unit, session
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
        stream = graph.astream
        inputs = []

        async def repair_stream(value, config, **options):
            inputs.append(value)
            if ctx.driver == (2, 1):
                options["interrupt_before"] = ["model"]
            async for part in stream(value, config, **options):
                yield part

        with patch.object(graph, "astream", repair_stream):
            await fixture.adapter.drive(spec.ref, spec, ctx)
            checkpoint = await graph.aget_state(graph_config)
            assert (
                checkpoint.next == ("model",)
                and checkpoint.values["messages"][-1].id == "mc:repair:1:1"
            )
            assert ctx.outputs.owed()
            ctx.driver = (2, 2)
            result = await fixture.adapter.drive(spec.ref, spec, ctx)
        assert inputs[0]["messages"][0].id == "mc:repair:1:1" and inputs[1:] == [None]
        assert not ctx.outputs.owed()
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
        inputs = {
            "source": case_source(f"{cell}/suite.py"),
            "references": reference_inputs,
            **kwargs,
        }
        cases.setdefault(cell, {}).setdefault(name, inputs)
        if cell in recordings:
            return await run_case(*args, **kwargs)
        recording = SessionRecording()
        with recording.observe():
            result = await run_case(*args, **kwargs)
        recordings[cell] = recording.document(result[1])
        return result

    from tests.conformance.deep_agents.receive_files.suite import verify as receive_files
    from tests.conformance.deep_agents.return_files.suite import verify as return_files
    from tests.conformance.deep_agents.return_structured.suite import verify as return_structured
    from tests.conformance.deep_agents.submit_tool.suite import verify as submit_tool

    observations = {"receive_files": await receive_files(fixture, first, exercise)}
    observations["return_structured"] = await return_structured(fixture, first, exercise)
    observations["return_files"] = await return_files(fixture, first, exercise)
    observations["submit_tool"] = await submit_tool(fixture, first, exercise)
    from tests.conformance.deep_agents.instruction_channel.suite import verify_instruction
    from tests.conformance.deep_agents.session_log.suite import verify_session_log_and_usage

    async def instruction_case(name, *args, **kwargs):
        return await exercise("instruction_channel", name, *args, **kwargs)

    attempts = await verify_instruction(fixture, first + 7, instruction_case, tool)
    cases["instruction_channel"]["two_attempts"] = {
        "source": case_source("instruction_channel/suite.py"),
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
                "source": case_source("session_log/suite.py"),
                "assertions": case_source(f"{cell}/suite.py"),
                **script,
                "duplicate": "checkpoints",
                "compare_recorded_entries": replay,
            }
        }
        recordings[cell] = recording.document(rows)
    for cell, inputs in cases.items():
        verify_cell(
            cell,
            inputs,
            recordings[cell],
            record=record is True or bool(record and cell in record),
            observations=observations.get(cell),
        )
    return list(cases)
