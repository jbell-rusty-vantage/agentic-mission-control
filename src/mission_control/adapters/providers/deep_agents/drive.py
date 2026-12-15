"""Drive one durable package stream on the worker's event loop."""

import asyncio
import json
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import replace
from time import monotonic
from typing import Any, cast
from uuid import uuid4

from langchain.agents.middleware.types import AgentState
from langchain_core.exceptions import ModelRefusalError
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import CheckpointTuple
from langgraph.errors import GraphDrained
from langgraph.pregel._task_status import read_task_statuses
from langgraph.runtime import RunControl
from langgraph.types import Command, StateSnapshot
from langsmith import tracing_context

from mission_control.adapters.local.workspace_notebook import WorkspaceNotebook
from mission_control.application.ports.blob_custody_port import BlobBytes
from mission_control.application.ports.provider_port import (
    DriveContext,
    DriveResult,
    ProviderRefused,
    SessionRef,
    SessionSpec,
    TurnUncertain,
)
from mission_control.domain.agents.agent_configuration import EffectiveAgentConfig
from mission_control.domain.engine.session_wire import DriveKind, ResumeClass
from mission_control.domain.engine.unit_wire import UnitRef
from mission_control.domain.record.entry_kinds import fault_fingerprint
from mission_control.domain.record.entry_types import EntryActor, StoredBody
from mission_control.domain.sandbox.research_workspace import GUIDE_PATH, layout_note, stage_layout
from mission_control.domain.sandbox.schema_workspace import schema_note
from mission_control.domain.surface.edge_types import TenantId

from .checkpoint_store import DriverSuperseded, config_for, session_config
from .classify import classify, saved_messages
from .delivery import opening
from .graph_surface import DeepAgentGraph
from .input_media import Content, record_text
from .input_receipts import attest_restore
from .kernel.command_boundary import command_updates
from .mapper import StreamMapper
from .release_decision import ReleaseDecision
from .run_context import CURRENT_RUN, RunContext
from .schema_tool import schema_files, stage_schema
from .script_hold import wait_for_hold
from .session_files import backend_of, place_files
from .workspace_layout import check_tools, place_layout


async def _record_input(
    ctx: DriveContext,
    custody: BlobBytes,
    unit: UnitRef,
    identity: str,
    text: Content,
) -> HumanMessage:
    recorded = record_text(text)
    data = recorded.encode()
    digest = await custody.put(TenantId(unit.tenant), data, "text/plain")
    await ctx.record.open_and_close(
        "message",
        (identity,),
        facts={"message_id": identity, "role": "system", "chars": len(recorded)},
        actor=EntryActor("engine", None),
        body=StoredBody(digest, len(data), "text/plain"),
    )
    return HumanMessage(content=text, id=identity)


async def _input(
    session: SessionRef,
    run: RunContext,
    klass: ResumeClass,
    config: RunnableConfig,
    mapper: StreamMapper,
) -> DriveResult | Mapping[str, Any] | Command[str] | None:
    ctx, unit = run.ctx, session.unit
    first = f"mc:opening:{unit.attempt}:{session.session}"
    if klass == "not_started":
        text, files = await opening(run.custody, session, ctx.delivery)
        if any(path.startswith("/skills/") for path in files):
            raise ProviderRefused("CONFIGURATION_CHANGED", "composition")
        if isinstance(run.cfg, EffectiveAgentConfig):
            for skill in run.cfg.skills:
                for path, content in skill.files.items():
                    files[f"/skills/{skill.name}/{path}"] = {
                        "content": content,
                        "encoding": "utf-8",
                    }
        schema = stage_schema(run.cfg)
        if schema is not None and schema.mode == "auto":
            files.update(await schema_files(run.custody, unit.tenant, schema))
        run.first_input = True
        message = await _record_input(ctx, run.custody, unit, first, text)
        if getattr(run.spec.native, "mc_verified_delivery", False):
            message.additional_kwargs["mc_workspace_generation"] = str(uuid4())
            await attest_restore(run, message.additional_kwargs["mc_workspace_generation"])
        opening_messages = [message]
        tools = getattr(getattr(run.cfg, "sandbox", None), "required_tools", ())
        if tools:
            availability = await check_tools(backend_of(run.spec.native), tools)
            opening_messages.append(
                await _record_input(
                    ctx,
                    run.custody,
                    unit,
                    f"mc:runtime:{unit.attempt}:{session.session}",
                    availability,
                )
            )
        if layout := stage_layout(run.cfg):
            # Do not replace an upstream artifact or quietly change its receipt.
            previous = files.pop(GUIDE_PATH, None)
            if previous and previous.get("content") != layout.guide:
                raise ProviderRefused("CONFIGURATION_CHANGED", "workspace_guide")
            await place_layout(backend_of(run.spec.native), layout)
            opening_messages.append(
                await _record_input(
                    ctx,
                    run.custody,
                    unit,
                    f"mc:workspace:{unit.attempt}:{session.session}",
                    layout_note(layout),
                )
            )
        if schema is not None:
            opening_messages.append(
                await _record_input(
                    ctx,
                    run.custody,
                    unit,
                    f"mc:schema:{unit.attempt}:{session.session}",
                    schema_note(schema, placed=schema.mode == "auto"),
                )
            )
        memory = getattr(ctx, "memory", None)
        if isinstance(memory, dict):
            opening_messages.append(
                await _record_input(
                    ctx,
                    run.custody,
                    unit,
                    f"mc:memory:{unit.attempt}:{session.session}:{memory['version']}",
                    f"Stage memory from session {memory['source_session']}, "
                    f"version {memory['version']}\n{memory['text']}",
                )
            )
        note = getattr(ctx, "relay_note", None)
        if note:
            document = json.loads(await run.custody.get(TenantId(unit.tenant), note))
            opening_messages.append(
                await _record_input(
                    ctx,
                    run.custody,
                    unit,
                    f"mc:relay:{unit.attempt}:{session.session}",
                    f"Prior session summary\n{document['summary']}\n"
                    f"Retained obligations\n{document['block']}",
                )
            )
        backend = backend_of(run.spec.native)
        if backend is not None:
            # 10, 7.10: inputs under /inputs, skills under /skills and a restored workspace are
            # placed in the sandbox before the first turn; the files channel stays empty.
            await place_files(backend, files)
            files = {}
        return {
            "messages": opening_messages,
            **({"files": files} if files or backend is None else {}),
        }
    if klass in {"at_point", "mid_turn"}:
        if getattr(ctx, "resume_from_pause", False) is True:
            # LangGraph drains after the before-model node. Its successor would otherwise
            # execute one model turn before seeing commands accepted during that pause.
            snapshot = await cast(DeepAgentGraph, run.spec.native).aget_state(config)
            step = snapshot.metadata.get("step", 0) if snapshot.metadata else 0
            updates = await command_updates(run, cast(AgentState[Any], snapshot.values), step + 1)
            if updates:
                return Command(update=updates)
        return None
    if klass == "waiting":
        if ctx.release is None:
            return DriveResult("waiting", None, mapper.point, mapper.wait_id)
        return Command(resume=ctx.release)
    state: StateSnapshot = await cast(Any, run.spec.native).aget_state(config)
    messages = state.values.get("messages", [])
    repair = f"mc:repair:{unit.attempt}:{ctx.repair_number}"
    latest_human = next((m.id for m in reversed(messages) if isinstance(m, HumanMessage)), None)
    if ctx.repair and latest_human != repair:
        text = (
            "Mission Control: these outputs are still owed: "
            + ", ".join(ctx.repair)
            + ". Submit each with submit_output."
        )
        return {"messages": [await _record_input(ctx, run.custody, unit, repair, text)]}
    # A historical selection can predate a fault on a later repair turn.
    # Its terminal reply is authoritative for that branch.
    if "mc_resume_selection" not in config.get("metadata", {}):
        fault = await ctx.record.newest_fault(session.session)
        if fault:
            return DriveResult("ended", fault, mapper.point, None)
    if messages and _truncated(messages[-1]):
        run.end = "cut_short"
    return await _finish(run, session, mapper)


def _truncated(message: object) -> bool:
    return isinstance(message, AIMessage) and (
        message.response_metadata.get("normalized_finish_reason") == "length"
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


def _needs_historical_replay(latest: CheckpointTuple, origin: object, release: object) -> bool:
    if latest.checkpoint["id"] != origin:
        return True
    if not isinstance(release, Mapping):
        return False
    # Parallel tasks can finish independently. Their output is durable before the
    # superstep advances, so the checkpoint ID alone cannot identify a new answer.
    return any(
        status.finished and any(question.id in release for question in status.interrupts)
        for status in read_task_statuses(latest.pending_writes or []).values()
    )


async def _consume(
    run: RunContext,
    session: SessionRef,
    inputs: Mapping[str, Any] | Command[str] | None,
    config: RunnableConfig,
    mapper: StreamMapper,
    flush: asyncio.Task[None],
) -> DriveResult:
    graph = cast(Any, run.spec.native)
    origin = session.handle.get("checkpoint_id")
    if isinstance(inputs, Command) and isinstance(inputs.resume, Mapping):
        handle = config["configurable"]
        anchor = mapper.release_anchor
        if not isinstance(anchor, str):
            raise TurnUncertain(mapper.point)
        decision = ReleaseDecision(
            graph.checkpointer,
            config_for(handle["thread_id"], handle["checkpoint_ns"], anchor),
            config.get("metadata", {}).get("mc_resume_selection", handle["thread_id"]),
            run.ctx.driver[0],
        )
        await decision.start(
            inputs.resume, await graph.aget_state(config), fresh="checkpoint_id" in handle
        )
        if decision.bound is None and "checkpoint_id" in handle:
            latest = await graph.checkpointer.aget_tuple(
                config_for(handle["thread_id"], handle["checkpoint_ns"])
            )
            if latest and _needs_historical_replay(latest, origin, inputs.resume):
                # A historical Command keeps the old task's cached answers on this pin.
                # Create an independent interrupt occurrence before delivering the release.
                replay = await _stream(run, session, None, config, mapper, flush)
                if replay.kind == "ended":
                    raise TurnUncertain(replay.point)
                if replay.kind != "waiting":
                    return replay
        handle.pop("checkpoint_id", None)
        pending = await graph.aget_state(config)
        answer = await decision.command(inputs.resume, pending)
        if answer is None:
            if not pending.interrupts:
                raise TurnUncertain(mapper.point)
            return DriveResult("waiting", None, mapper.point, str(pending.interrupts[0].value))
        inputs = Command(resume=answer)
    return await _stream(run, session, inputs, config, mapper, flush)


async def _stream(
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
            if (
                part["type"] == "checkpoints"
                and part["data"]["config"]["configurable"]["checkpoint_ns"] == mapper.namespace
                and not part["data"].get("next")
            ):
                flush.cancel()
                with suppress(asyncio.CancelledError):
                    await flush
                model = graph.mc_model
                if getattr(model, "hold_dir", None) and model.script.replies:
                    await wait_for_hold(model.hold_dir, model.script.replies[-1].hold, "after_run")
            await mapper.part(part)
            if run.ctx.cancelled():
                run.control.request_drain("interrupted")
        if mapper.point is not None:
            # A named StateSnapshot lists historical interrupts. Inspect this exact
            # checkpoint's live task writes, including answers in the still-open step.
            saved = await graph.checkpointer.aget_tuple({"configurable": mapper.point.handle})
            if saved is None:
                raise ValueError("The driven graph's reported checkpoint is missing")
            statuses = read_task_statuses(saved.pending_writes or [])
            for status in statuses.values():
                if status.pending_interrupts:
                    wait_id = str(status.pending_interrupts[0].value)
                    return DriveResult("waiting", None, mapper.point, wait_id)
            if run.end == "complete" and (
                run.ctx.driver != (1, 1) or "checkpoint_id" in session.handle
            ):
                # A recovered graph can commit cached after-model writes without invoking
                # that middleware again. Its final reply still carries the finish reason.
                messages = await saved_messages(graph.checkpointer, saved.config)
                if messages and _truncated(messages[-1]):
                    if messages[-1].id:
                        run.disposition_turn = messages[-1].id
                    run.end = "cut_short"
    except GraphDrained as error:
        return DriveResult(cast(DriveKind, error.reason), None, mapper.point, None)
    except DriverSuperseded:
        return DriveResult("interrupted", None, mapper.point, None)
    except ModelRefusalError as error:
        # The refusal middleware returns the assembled reply on its error instead of a node update.
        if isinstance(error.raw_message, AIMessage):
            if error.raw_message.id:
                run.disposition_turn = error.raw_message.id
            await mapper.close_message(error.raw_message)
        run.end = "declined"
    return await _finish(run, session, mapper)


async def _finish(run: RunContext, session: SessionRef, mapper: StreamMapper) -> DriveResult:
    if run.end != "complete":
        if run.disposition_turn is None:
            raise ValueError("A provider disposition must identify its recorded model turn.")
        await run.ctx.record.open_and_close(
            "fault",
            (session.session, f"{run.end}/{run.disposition_turn}"),
            actor=EntryActor("provider", run.spec.pin.provider),
            facts={
                "kind": run.end,
                "code": None,
                "reason": None,
                "fingerprint": fault_fingerprint(run.end, None, None),
            },
        )
    return DriveResult("ended", run.end, mapper.point, None)


async def _with_background(
    operation: asyncio.Task[DriveResult], background: asyncio.Task[None]
) -> DriveResult:
    try:
        done, _ = await asyncio.wait((operation, background), return_when=asyncio.FIRST_COMPLETED)
        if background in done and not background.cancelled():
            background.result()
        return await operation
    finally:
        operation.cancel()
        background.cancel()
        await asyncio.gather(operation, background, return_exceptions=True)


async def _execute(
    run: RunContext,
    session: SessionRef,
    config: RunnableConfig,
    mapper: StreamMapper,
) -> DriveResult:
    graph = cast(Any, run.spec.native)
    ctx = run.ctx
    try:
        if ctx.driver != (1, 1):
            relay = await ctx.record.entry("relay", (session.unit.attempt, session.session))
            if relay is not None and relay.state == "closed" and relay.body is not None:
                await graph.checkpointer.claim(
                    ctx.driver, thread_id=config["configurable"]["thread_id"]
                )
                return DriveResult("relay", None, None, None)
        klass, mapper.point = await classify(graph, config, run.spec, ctx, mapper=mapper)
    except DriverSuperseded:
        return DriveResult("interrupted", None, None, None)
    token = CURRENT_RUN.set(run)
    try:
        if klass == "uncertain":
            raise TurnUncertain(mapper.point)
        inputs = await _input(session, run, klass, config, mapper)
        if isinstance(inputs, DriveResult):
            return inputs
        flush = asyncio.create_task(_flush_each_second(ctx))
        stream = asyncio.create_task(_consume(run, session, inputs, config, mapper, flush))
        return await _with_background(stream, flush)
    finally:
        CURRENT_RUN.reset(token)
        ctx.beat(mapper.point)
        await ctx.record.flush()


async def drive(
    custody: BlobBytes,
    session: SessionRef,
    spec: SessionSpec,
    ctx: DriveContext,
    notebook: WorkspaceNotebook | None = None,
) -> DriveResult:
    graph = cast(Any, spec.native)
    config = session_config(session)
    thread, namespace = (config["configurable"][k] for k in ("thread_id", "checkpoint_ns"))
    config["recursion_limit"] = 1_000_000_000
    if session != spec.ref:
        spec = replace(spec, ref=session, session=session.session, unit=session.unit)
    cfg = graph.mc_config
    selected = (
        notebook
        if notebook
        and isinstance(cfg, EffectiveAgentConfig)
        and str(cfg.model.ref) in notebook.models
        else None
    )
    run = RunContext(ctx, spec, custody, RunControl(), cfg, notebook=selected)
    mapper = StreamMapper(
        ctx.record,
        namespace,
        run.cfg.skills if isinstance(run.cfg, EffectiveAgentConfig) else (),
        session.session,
    )
    if (backend := backend_of(spec.native)) is not None:
        mapper.sandbox = backend.id
    ctx.record.batch.owner = (thread, ctx.driver)
    with tracing_context(enabled=False):
        # Recovery may need to traverse many durable checkpoints before the stream starts.
        heartbeat = asyncio.create_task(_heartbeat(run, mapper))
        execution = asyncio.create_task(_execute(run, session, config, mapper))
        try:
            return await _with_background(execution, heartbeat)
        except DriverSuperseded:
            return DriveResult("interrupted", None, mapper.point, None)
