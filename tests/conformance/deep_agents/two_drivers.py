"""Exercise two concurrent executions of the same compiled, session-scoped graph."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tests.conformance.agent_configuration import catalog_item, worker_config
from tests.conformance.deep_agents.case_sets import submit
from tests.conformance.deep_agents.driver_record_walk import verify_record_fence

from mission_control.adapters.postgres.wrappers import reads
from mission_control.adapters.providers.deep_agents import model_factory, script_hold
from mission_control.adapters.providers.deep_agents.checkpoint_store import (
    DriverSuperseded,
    config_for,
)
from mission_control.adapters.providers.deep_agents.model_factory import ModelSettings
from mission_control.adapters.providers.deep_agents.run_context import CURRENT_RUN
from mission_control.application.ports.provider_port import Composition, PointHandle
from mission_control.domain.agents.agent_configuration import ConfigOutput, standing_text
from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control.domain.engine.sealed_plan import SealedPlan


async def verify_two_drivers(fixture, session):
    await verify_record_fence(fixture, session + 2)
    with TemporaryDirectory() as directory:
        reply = submit("result", "finished")
        reply["hold"] = {"name": "replied", "at": "after_model"}
        model = {
            "kind": "scripted",
            "scripts": {"default": {"replies": [reply], "when_exhausted": "stop"}},
        }
        output = ConfigOutput("result", "text", "text/plain", True, False, None, ())
        cfg = worker_config(
            "provider:deep_agents",
            catalog_item("model:two-drivers@1", model),
            "Return the requested result.",
            (output,),
        )
        plan = SealedPlan(
            fixture.unit.address, fixture.unit.attempt, (), hash_bytes(b"two drivers")
        )
        composition = Composition(standing_text(cfg), (), None, 20000, plan.hash)
        with patch.object(model_factory, "SETTINGS", ModelSettings(hold_dir=directory)):
            spec = await fixture.adapter.materialize(
                cfg,
                composition,
                None,
                fixture.unit,
                session,
            )
        one, two = fixture.context(cfg, session), fixture.context(cfg, session)
        for driver in (one, two):
            assert driver.beat == fixture.outer.beat
            assert driver.cancelled == fixture.outer.cancelled
        one.delivery = two.delivery = (await fixture.adapter.deliver(spec, plan)).document
        two.driver = (1, 2)
        saver = spec.native.checkpointer
        checkpoints, refusals = [], []
        held = {(1, 1): asyncio.Event(), (1, 2): asyncio.Event()}
        wait = script_hold.wait_for_hold
        put, writes = saver.aput, saver.aput_writes

        async def observe_hold(directory, hold, at, tool=None):
            if hold and hold.at == at:
                held[CURRENT_RUN.get().ctx.driver].set()
            await wait(directory, hold, at, tool)

        async def observe_put(config, checkpoint, metadata, versions):
            driver = saver._driver(config["configurable"])
            try:
                result = await put(config, checkpoint, metadata, versions)
            except DriverSuperseded as exc:
                refusals.append((driver, exc.__cause__.message))
                raise
            checkpoints.append((driver, checkpoint["id"]))
            return result

        async def observe_writes(config, values, task_id, task_path=""):
            driver = saver._driver(config["configurable"])
            try:
                await writes(config, values, task_id, task_path)
            except DriverSuperseded as exc:
                refusals.append((driver, exc.__cause__.message))
                raise

        with (
            patch.object(script_hold, "wait_for_hold", observe_hold),
            patch.object(saver, "aput", observe_put),
            patch.object(saver, "aput_writes", observe_writes),
        ):
            async with asyncio.timeout(90), asyncio.TaskGroup() as tasks:
                old = tasks.create_task(fixture.adapter.drive(spec.ref, spec, one))
                await held[one.driver].wait()
                frontier = len(checkpoints)
                new = tasks.create_task(fixture.adapter.drive(spec.ref, spec, two))
                try:
                    await held[two.driver].wait()
                finally:
                    await asyncio.to_thread(Path(directory, "replied.release").touch)
        assert old.result().kind == "interrupted"
        assert (new.result().kind, new.result().end) == ("ended", "complete")
        assert refusals and set(refusals) == {(one.driver, "checkpoint_driver_superseded")}
        assert {driver for driver, _ in checkpoints[frontier:]} == {two.driver}
        rows = await fixture.entries(session)
        assert len({row.key for row in rows}) == len(rows)
        assert sum(row.kind == "output_submitted" for row in rows) == 1

        # Use a returned fork ref against the real saver. Its claimed thread, recorded opening,
        # and checkpoint writes must all belong to the new session.
        source = new.result().point
        assert isinstance(source, PointHandle)
        with patch.object(model_factory, "SETTINGS", ModelSettings(hold_dir=directory)):
            target = await fixture.adapter.materialize(
                cfg, composition, None, fixture.unit, session + 1
            )
        fork = await fixture.adapter.resume_at(target, source, fork=True)
        assert fork.handle["thread_id"] != target.ref.handle["thread_id"]
        context = fixture.context(cfg, target.session)
        context.delivery = (await fixture.adapter.deliver(target, plan)).document
        result = await fixture.adapter.drive(fork, target, context)
        assert (
            result.kind == "ended" and result.point.handle["thread_id"] == fork.handle["thread_id"]
        )
        assert result.point.handle["checkpoint_id"] != source.handle["checkpoint_id"]
        original = await spec.native.aget_state(config_for(source.handle["thread_id"]))
        assert original.config["configurable"]["checkpoint_id"] == source.handle["checkpoint_id"]
        assert await fixture.entries(session) == rows
        state = await target.native.aget_state(config_for(fork.handle["thread_id"]))
        assert f"mc:opening:{fixture.unit.attempt}:{target.session}" in [
            message.id for message in state.values["messages"]
        ]
        retry = fixture.context(cfg, target.session)
        retry.delivery, retry.driver = context.delivery, (1, 2)
        with patch.object(target.native, "astream", side_effect=AssertionError("fork restarted")):
            finished = await fixture.adapter.drive(fork, target, retry)
        assert finished.kind == "ended" and finished.point == result.point
        (opening,) = [
            r
            for r in await fixture.entries(target.session)
            if r.facts.get("message_id") == f"mc:opening:{fixture.unit.attempt}:{target.session}"
        ]
        assert opening.state == "closed" and opening.reopened == 0

        opening_id = f"mc:opening:{fixture.unit.attempt}:{target.session}"
        async for earlier in target.native.aget_state_history(config_for(fork.handle["thread_id"])):
            if earlier.next == ("model",) and opening_id in [
                m.id for m in earlier.values.get("messages", ())
            ]:
                break
        else:
            raise AssertionError("A nonterminal model checkpoint is required")
        selected = PointHandle("provider_checkpoint", earlier.config["configurable"], None)
        assert selected.handle["checkpoint_id"] != result.point.handle["checkpoint_id"]
        in_place = await fixture.adapter.resume_at(spec, selected, fork=False)
        assert in_place.session == target.session and in_place.session != spec.session
        repair = fixture.context(cfg, target.session)
        repair.delivery, repair.driver = context.delivery, (2, 1)
        advanced = await fixture.adapter.drive(in_place, spec, repair)
        assert advanced.kind == "ended" and advanced.point != result.point
        handle = advanced.point.handle
        (owned,) = await reads.provider_checkpoint_get(
            fixture.pool,
            fixture.scope,
            handle["thread_id"],
            handle["checkpoint_ns"],
            handle["checkpoint_id"],
        )
        assert (owned.thread_id, owned.session) == (in_place.handle["thread_id"], in_place.session)
        assert owned.metadata["mc_resume_selection"].endswith(str(selected.handle["checkpoint_id"]))
        repair.driver = (2, 2)
        with patch.object(
            spec.native, "astream", side_effect=AssertionError("selected point restarted")
        ):
            continued = await fixture.adapter.drive(in_place, spec, repair)
        assert continued.point == advanced.point
        return {"model": model, "output": output, "drivers": (one.driver, two.driver)}
