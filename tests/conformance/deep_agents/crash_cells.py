"""Compare the session's checkpoints, history gaps and record across real worker kills."""

import asyncio
import json
from datetime import datetime
from importlib.metadata import version
from pathlib import Path
from uuid import UUID

import yaml
from pydantic_core import to_jsonable_python
from tests.conformance.deep_agents.cell_evidence import comparable_entries
from tests.conformance.deep_agents.record_fixture import real_provider

from mission_control.adapters.providers.deep_agents.checkpoint_store import config_for, thread_id
from mission_control.adapters.providers.deep_agents.classify import saved_files, saved_messages
from mission_control.application.ports.provider_port import SessionRef
from mission_control.domain.engine.unit_wire import UnitRef


async def snapshot(env, run):
    tenant = yaml.safe_load(await asyncio.to_thread(Path(env["MC_INSTALLATION_FILE"]).read_bytes))[
        "tenant"
    ]
    unit = UnitRef(UUID(tenant["id"]), tenant["application"], UUID(run), "scan", 1)
    thread = thread_id(unit.run_id, unit.address, 1, 1)
    ref = SessionRef(unit, 1, {"thread_id": thread})
    config = config_for(thread)
    async with real_provider(env, unit) as fixture:
        saver = fixture.adapter._saver(ref)
        latest = await saver.aget_tuple(config)
        assert latest is not None
        sink = fixture.recorder.sink(unit, 1, provider="provider:deep_agents")
        return {
            "checkpoint": latest.config["configurable"],
            "checkpoint_time": latest.checkpoint["ts"],
            "messages": to_jsonable_python(await saved_messages(saver, config)),
            "files": await saved_files(saver, config),
            "gap": await fixture.adapter.history_gap(ref, sink),
            "rows": await fixture.entries(1),
        }


def verify_crash(case, folder, before, after):
    old = json.loads((folder / "execution-1-1.json").read_bytes())
    new = json.loads((folder / "execution-1-2.json").read_bytes())
    assert old["class"] == "not_started"
    assert new["point"] == before["checkpoint"]
    allowed = {
        "ac-2": {"at_point", "mid_turn"},
        "ac-3": {"mid_turn", "at_point", "ended_unobserved", "ended"},
        "record-ac-3": {"mid_turn"},
        "log-completeness": {"ended_unobserved"},
    }
    assert new["class"] in allowed[case], new["class"]
    assert after["messages"][: len(before["messages"])] == before["messages"]
    assert len({m["id"] for m in after["messages"]}) == len(after["messages"])
    if case == "ac-2":
        assert len(old["model_requests"]) == len(new["model_requests"]) == 1
        assert old["model_replies"] == new["model_replies"]
    else:
        assert len(old["model_requests"]) == 1 and not new["model_requests"]
    assert after["files"] == before["files"]
    assert not after["gap"]
    (end,) = [row for row in after["rows"] if row.kind == "session_ended"]
    assert end.facts["complete"] is True and end.facts["gap_count"] == 0
    if case == "log-completeness":
        final = next(
            row
            for row in after["rows"]
            if row.kind == "point" and row.facts["handle"] == before["checkpoint"]
        )
        assert final.filled_in and final.time == datetime.fromisoformat(before["checkpoint_time"])
        if (folder / "delay-tool-close").exists():
            (tool,) = [r for r in after["rows"] if r.kind == "tool_call"]
            assert old["buffered_tool_closes"] == [tool.key]
            assert tool.key in before["gap"]
            assert tool.filled_in and tool.state == "closed" and tool.reopened == 1
        assert before["gap"] and set(before["gap"]) <= {
            row.key for row in after["rows"] if row.filled_in
        }
    return {
        "pin": version("deepagents"),
        **{key: old[key] + new[key] for key in ("stream_parts", "model_requests", "model_replies")},
        "entries": comparable_entries(after["rows"]),
    }


def crash_inputs(cases):
    from tests.acceptance.provider_resume_walks import crash_input

    return {case: crash_input(case, conformance=True) for case in cases}


def verify_crash_cells(*, record=False):
    from tests.conformance.deep_agents.log_completeness.suite import verify as complete_log
    from tests.conformance.deep_agents.resume_session.suite import verify as resume_session

    resume_session(record=record)
    complete_log(record=record)
