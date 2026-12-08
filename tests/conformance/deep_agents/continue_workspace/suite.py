"""Exercise generation-specific restoration through the installed worker adapter."""

from dataclasses import replace
from unittest.mock import patch

import pytest
from tests.conformance.deep_agents.case_sets import input_entry, run_case, tool

from mission_control.adapters.providers.deep_agents import drive
from mission_control.adapters.providers.deep_agents.scripted_model import ScriptedChatModel
from mission_control.application.ports.provider_port import ProviderRefused
from mission_control.domain.engine.sealed_plan import WorkspaceSource


async def verify(fixture, first, exercise):
    cell = "continue_workspace"
    writes = [
        tool("write_file", file_path="/evidence.txt", content="from producer"),
        {"text": "done"},
    ]
    # A clean workspace gives this cell a replay-stable reference recording.
    await exercise(cell, "fresh_workspace", fixture, first + 122, replies=writes)
    producer, _, _, _ = await exercise(
        cell, "snapshot_source", fixture, first + 123, replies=writes, verified_delivery=True
    )
    digest, _ = await fixture.adapter.workspace_snapshot(producer.ref)
    source = WorkspaceSource(producer.unit.address, producer.unit.attempt, producer.session, digest)
    args = {
        "workspace_source": source,
        "verified_delivery": True,
        "replies": [tool("read_file", file_path="/evidence.txt"), {"text": "done"}],
    }
    _, rows, document, state = await exercise(
        cell, "restore_without_inputs", fixture, first + 124, **args
    )
    assert not document["items"] and document["restore"]["hash"] == digest
    restored, empty = [row for row in rows if row.kind == "plan_delivered"]
    assert restored.body.hash != empty.body.hash
    assert any(
        "from producer" in str(m.content) for m in state.values["messages"] if m.type == "tool"
    )
    required = await input_entry(fixture, "required", b"required", "file")
    optional = await input_entry(fixture, "optional", b"present optional", "file")
    optional = replace(optional, form="optional")
    original = drive.opening

    async def withhold(*params):
        text, files = await original(*params)
        del files["/inputs/optional/source"]
        return text, files

    # Fault the installation while the production gate and stores remain active.
    with (
        patch.object(drive, "opening", withhold),
        patch.object(ScriptedChatModel, "_astream") as model,
    ):
        with pytest.raises(ProviderRefused) as error:
            await run_case(
                fixture,
                first + 125,
                replies=[{"text": "unused"}],
                entries=(required, optional),
                verified_delivery=True,
            )
        assert error.value.code == "INPUT_LOST"
        model.assert_not_called()

    attest = drive.attest_restore

    async def stale_generation(context, generation):
        await attest(context, "previous-workspace-generation")

    with (
        patch.object(drive, "attest_restore", stale_generation),
        patch.object(ScriptedChatModel, "_astream") as model,
    ):
        with pytest.raises(ProviderRefused) as error:
            await run_case(fixture, first + 126, **args)
        assert error.value.code == "CONFIGURATION_CHANGED"
        model.assert_not_called()

    _, rows, _, _ = await exercise(cell, "replacement_generation", fixture, first + 127, **args)
    replacement, _ = [row for row in rows if row.kind == "plan_delivered"]
    assert replacement.body.hash != restored.body.hash
    return {
        "restored_files": 1,
        "ordinary_inputs": 0,
        "restore_attestations": 2,
        "withheld_present_optional_model_calls": 0,
        "stale_restore_model_calls": 0,
    }
