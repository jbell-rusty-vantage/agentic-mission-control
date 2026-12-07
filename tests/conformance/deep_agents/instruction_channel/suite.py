"""Observe the actual model boundary and exercise the pinned reference surfaces."""

import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pytest

from mission_control.adapters.providers.deep_agents import materializer
from mission_control.adapters.providers.deep_agents.scripted_model import ScriptedChatModel
from mission_control.application.ports.provider_port import Composition, ProviderRefused
from mission_control.domain.agents.agent_configuration import standing_text
from mission_control.domain.engine.canonical_json import hash_bytes


async def verify_instruction(fixture, first, run_case, tool):
    standing = b"Use only the delivered sources."
    boundary_messages = []
    repeated = []
    original = ScriptedChatModel._chunks

    def observe(self, messages):
        system = [message for message in messages if message.type == "system"]
        assert len(system) == 1 and system[0].text.encode() == standing
        boundary_messages.append([m.content for m in messages if m.type != "system"])
        yield from original(self, messages)

    with patch.object(ScriptedChatModel, "_chunks", observe):
        for index, model_name in enumerate(("scripted", "claude-sonnet-4-6")):
            spec, _, _, state = await run_case(
                model_name,
                fixture,
                first + index,
                model_name=model_name,
                replies=[tool("ls", path="/"), {"text": "ok"}],
            )
            assert spec.instruction_hash == hash_bytes(standing)
            if index == 0:
                baseline = spec.tools_hash
            assert baseline == spec.tools_hash
            cfg = spec.native.mc_config
            next_attempt = await fixture.adapter.materialize(
                cfg,
                Composition(standing_text(cfg), (), None, 20000, spec.composition_hash),
                None,
                replace(fixture.unit, attempt=fixture.unit.attempt + 1),
                spec.session,
            )
            repeated.append(
                {
                    "model": cfg.model.body,
                    "instruction": standing_text(cfg),
                    "attempts": [fixture.unit.attempt, next_attempt.unit.attempt],
                }
            )
            assert (next_attempt.instruction_hash, next_attempt.tools_hash) == (
                spec.instruction_hash,
                spec.tools_hash,
            )
            assert len(boundary_messages) == 2
            history = [m.content for m in state.values["messages"]]
            assert boundary_messages == [history[:1], history[:-1]]
            boundary_messages.clear()

    for filename, reason in (("middleware.json", "stack"), ("tools.json", "tools")):
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            references = {}
            for name in ("middleware.json", "tools.json"):
                entries = json.loads((materializer.REFERENCE / name).read_text())
                if name == filename:
                    entries[0] = "unexpected"
                references[name] = entries
                (directory / name).write_text(json.dumps(entries))
            with (
                patch.object(materializer, "REFERENCE", directory),
                pytest.raises(ProviderRefused) as failure,
            ):
                await run_case(
                    f"changed_{reason}",
                    fixture,
                    first + 2,
                    reference_inputs=references,
                    replies=[{"text": "unreachable"}],
                )
            assert (failure.value.code, failure.value.reason) == ("PROVIDER_DRIFT", reason)
    with pytest.raises(ProviderRefused) as failure:
        await run_case(
            "reserved_model_name",
            fixture,
            first + 2,
            model_name="closed:route",
            replies=[{"text": "unreachable"}],
        )
    assert (failure.value.code, failure.value.reason) == ("PROVIDER_DRIFT", "model_name")
    return repeated
