"""Drive one durable package stream on the worker's event loop."""

import asyncio
from collections.abc import Mapping
from contextlib import suppress
from time import monotonic
from typing import Any, cast

from langchain_core.exceptions import ModelRefusalError
from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.errors import GraphDrained
from langgraph.runtime import RunControl
from langgraph.types import Command, StateSnapshot
from langsmith import tracing_context

from mission_control.application.ports.blob_custody_port import BlobBytes
from mission_control.application.ports.provider_port import (
    DriveContext,
    DriveResult,
    SessionRef,
    SessionSpec,
)
from mission_control.domain.engine.session_wire import DriveKind
from mission_control.domain.engine.unit_wire import UnitRef
from mission_control.domain.record.entry_kinds import fault_fingerprint
from mission_control.domain.record.entry_types import EntryActor, StoredBody
from mission_control.domain.surface.edge_types import TenantId

from .checkpoint_store import DriverSuperseded, config_for
from .classify import resume_state
from .delivery import opening
from .mapper import StreamMapper
from .run_context import CURRENT_RUN, RunContext
from .script_hold import wait_for_hold


async def _record_input(
    ctx: DriveContext,
    custody: BlobBytes,
    unit: UnitRef,
    identity: str,
    text: str,
) -> HumanMessage:
    data = text.encode()
    digest = await custody.put(TenantId(unit.tenant), data, "text/plain")
    await ctx.record.open_and_close(
        "message",
        (identity,),
        facts={"message_id": identity, "role": "system", "chars": len(text)},
        actor=EntryActor("engine", None),
        body=StoredBody(digest, len(data), "text/plain"),
    )
    return HumanMessage(content=text, id=identity)


async def _input(
    session: SessionRef,
    run: RunContext,
    state: StateSnapshot,
    mapper: StreamMapper,
) -> DriveResult | Mapping[str, Any] | Command[str] | None:
    ctx, unit = run.ctx, session.unit
    messages = state.values.get("messages", []) if state.values else []
    first = f"mc:opening:{unit.attempt}:{session.session}"
    if not any(m.id == first for m in messages):
        text, files = await opening(run.custody, session, ctx.delivery)
        return {
            "messages": [await _record_input(ctx, run.custody, unit, first, text)],
            "files": files,
        }
    if state.interrupts:
        if ctx.release is None:
            return DriveResult("waiting", None, mapper.point, str(state.interrupts[0].value))
        return Command(resume=ctx.release)
    if state.next:
        return None
    repair = f"mc:repair:{unit.attempt}:{ctx.repair_number}"
    if ctx.repair and not any(m.id == repair for m in messages):
        text = (
            "Mission Control: these outputs are still owed: "
            + ", ".join(ctx.repair)
            + ". Submit each with submit_output."
        )
        return {"messages": [await _record_input(ctx, run.custody, unit, repair, text)]}
    return DriveResult(
        "ended", await ctx.record.newest_fault(session.session) or "complete", mapper.point, None
    )


async def _heartbeat(run: RunContext, mapper: StreamMapper) -> None:
    started = monotonic()
    while True:
        await asyncio.sleep(10)
        run.ctx.beat(mapper.point)
        if run.ctx.cancelled():
            run.control.request_drain("interrupted")
        elif monotonic() - started >= run.ctx.segment_s:
            run.control.request_drain("segment")


async def _flush_each_second(ctx: DriveContext) -> None:
    while True:
        await asyncio.sleep(1)
        await ctx.record.flush()


async def _consume(
    run: RunContext,
    session: SessionRef,
    inputs: Mapping[str, Any] | Command[str] | None,
    config: RunnableConfig,
    mapper: StreamMapper,
    flush: asyncio.Task[None],
) -> DriveResult:
    graph = cast(Any, run.spec.native)
    try:
        async for part in graph.astream(
            inputs,
            config,
            stream_mode=["updates", "messages", "custom", "values", "checkpoints"],
            subgraphs=True,
            version="v2",
            control=run.control,
            durability="sync",
        ):
            if part["type"] == "checkpoints" and not part["data"].get("next"):
                flush.cancel()
                with suppress(asyncio.CancelledError):
                    await flush
                model = graph.mc_model
                if getattr(model, "hold_dir", None) and model.script.replies:
                    await wait_for_hold(model.hold_dir, model.script.replies[-1].hold, "after_run")
            await mapper.part(part)
            if run.ctx.cancelled():
                run.control.request_drain("interrupted")
        state = await graph.aget_state(config)
        if state.interrupts:
            return DriveResult("waiting", None, mapper.point, str(state.interrupts[0].value))
    except GraphDrained as error:
        return DriveResult(cast(DriveKind, error.reason), None, mapper.point, None)
    except DriverSuperseded:
        return DriveResult("interrupted", None, mapper.point, None)
    except ModelRefusalError:
        run.end = "declined"
    if run.end != "complete":
        await run.ctx.record.open_and_close(
            "fault",
            (session.session, run.end),
            actor=EntryActor("provider", run.spec.pin.provider),
            facts={
                "kind": run.end,
                "code": None,
                "reason": None,
                "fingerprint": fault_fingerprint(run.end, None, None),
            },
        )
    return DriveResult("ended", run.end, mapper.point, None)


async def _stream(
    run: RunContext,
    session: SessionRef,
    inputs: Mapping[str, Any] | Command[str] | None,
    config: RunnableConfig,
    mapper: StreamMapper,
) -> DriveResult:
    flush = asyncio.create_task(_flush_each_second(run.ctx))
    beat = asyncio.create_task(_heartbeat(run, mapper))
    stream = asyncio.create_task(_consume(run, session, inputs, config, mapper, flush))
    tasks: set[asyncio.Task[Any]] = {stream, beat, flush}
    pending = tasks.copy()
    try:
        # A background failure ends the drive even when the model stream is blocked.
        while stream in pending:
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                if not task.cancelled():
                    task.result()
        return stream.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def drive(
    custody: BlobBytes,
    session: SessionRef,
    spec: SessionSpec,
    ctx: DriveContext,
) -> DriveResult:
    graph = cast(Any, spec.native)
    thread = cast(str, session.handle["thread_id"])
    config = config_for(thread, checkpoint=cast(str | None, session.handle.get("checkpoint_id")))
    config["recursion_limit"] = 1_000_000_000
    run = RunContext(ctx, spec, custody, RunControl(), graph.mc_config)
    mapper = StreamMapper(ctx.record)
    with tracing_context(enabled=False):
        try:
            await graph.checkpointer.claim(ctx.driver, thread_id=thread)
        except DriverSuperseded:
            return DriveResult("interrupted", None, None, None)
        token = CURRENT_RUN.set(run)
        try:
            if ctx.driver != (1, 1):
                await ctx.record.abandon_open("worker_lost" if ctx.driver[1] > 1 else "interrupted")
            state = await graph.aget_state(config)
            mapper.point = await resume_state(
                state,
                graph.aget_state_history(config),
                ctx,
                mapper,
                f"mc:opening:{session.unit.attempt}:{session.session}",
            )
            inputs = await _input(session, run, state, mapper)
            if isinstance(inputs, DriveResult):
                return inputs
            return await _stream(run, session, inputs, config, mapper)
        finally:
            CURRENT_RUN.reset(token)
            ctx.beat(mapper.point)
            await ctx.record.flush()
