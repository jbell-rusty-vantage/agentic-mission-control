"""The scripted adapter joined to PostgreSQL checkpoints, the recorder and Blob custody."""

from tests.conformance.agent_configuration import catalog_item, worker_config
from tests.conformance.deep_agents.record_fixture import real_provider

from mission_control.adapters.providers.conformance.session import verify_scripted_submission
from mission_control.adapters.providers.deep_agents.checkpoint_store import (
    config_for,
)
from mission_control.application.ports.provider_port import Composition
from mission_control.domain.agents.agent_configuration import ConfigOutput
from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control.domain.engine.sealed_plan import SealedPlan
from mission_control.domain.engine.unit_wire import UnitRef
from mission_control.domain.surface.edge_types import TenantId


async def run_recorded_submission(env: dict[str, str], unit: UnitRef, session: int) -> dict:
    async with real_provider(env, unit) as fixture:
        output_name = f"conformance_{session}"
        output = ConfigOutput(output_name, "text", "text/plain", True, False, None, ())
        call = {
            "name": "submit_output",
            "args": {"output": output_name, "value": "one SDK", "stated": {}},
        }
        model = {
            "kind": "scripted",
            "scripts": {unit.address: {"replies": [{"tool_calls": [call]}]}},
        }
        cfg = worker_config(
            "provider:deep_agents", catalog_item("model:default@1", model), "test", (output,)
        )
        digest = hash_bytes(b"plan")
        ctx = fixture.context(cfg, session)
        spec, _ = await verify_scripted_submission(
            fixture.adapter,
            cfg,
            Composition("test", (), None, 20000, digest),
            unit,
            SealedPlan(unit.address, unit.attempt, (), digest),
            ctx,
            session=session,
        )
        address = f"{unit.address}/attempt:{unit.attempt}/session:{session}"
        entries = await fixture.entries(session)
        kinds = sorted({r.kind for r in entries})
        assert {
            "model_call",
            "message",
            "tool_call",
            "output_submitted",
            "point",
        } <= set(kinds), kinds
        assert [r.seq for r in entries] == list(range(1, len(entries) + 1))
        (submitted,) = [
            r for r in await fixture.recorder.list_submitted(unit) if r.name == output_name
        ]
        assert await fixture.custody.get(TenantId(unit.tenant), submitted.hash) == b"one SDK"
        checkpoint = await spec.native.checkpointer.aget_tuple(
            config_for(spec.ref.handle["thread_id"])
        )
        assert checkpoint is not None
        return {
            "session": address,
            "entries": len(entries),
            "kinds": kinds,
            "checkpoint": checkpoint.checkpoint["id"],
            "output": submitted.hash,
        }
