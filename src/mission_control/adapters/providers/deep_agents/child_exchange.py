"""Run an exchange on its own persisted child thread. Later answers reopen the same thread."""

from dataclasses import replace
from typing import Any

from langchain_core.messages import HumanMessage, ToolMessage
from langgraph.errors import GraphDrained
from langgraph.runtime import RunControl

from mission_control.adapters.postgres.scope import Scope
from mission_control.application.ports.provider_port import (
    DriveContext,
    SessionRef,
    SessionSpec,
)
from mission_control.domain.agents.agent_configuration import ChildProfile, EffectiveAgentConfig
from mission_control.domain.engine.canonical_json import hash_canonical
from mission_control.domain.engine.unit_wire import UnitRef
from mission_control.domain.surface.edge_types import TenantId

from .checkpoint_store import config_for
from .child_graph import build_child, child_opening
from .materializer import with_keys
from .model_factory import model_factory
from .run_context import CURRENT_RUN, RunContext


async def drive_exchange(
    adapter: Any,
    unit: UnitRef,
    session: int,
    profile: ChildProfile,
    cfg: EffectiveAgentConfig,
    ctx: DriveContext,
    name: str,
    number: int,
    thread: str,
    message: str,
    generation: int,
) -> tuple[str, str]:
    """Deliver an exchange once and return its question, report or relay reference.

    The checkpoint claim and drain loop share one context so a retry can resume
    the same child thread without injecting a second request.
    """
    saver = adapter.store.for_session(
        Scope(TenantId(unit.tenant), unit.application),
        unit.run_id,
        unit.address,
        unit.attempt,
        session,
    )
    await saver.claim(ctx.driver, thread_id=thread)
    keys = await adapter.resolve_keys(cfg, unit)
    ctx.record.patterns = replace(
        ctx.record.patterns,
        exact=tuple(
            dict.fromkeys((*ctx.record.patterns.exact, *(v for v in keys.values() if len(v) >= 8)))
        ),
    )
    model = model_factory(
        cfg.model.body,
        profile.name,
        adapter.production,
        vendor_models=adapter._vendor_models,
        keys=keys,
    )
    graph = build_child(
        cfg,
        model,
        profile,
        TenantId(unit.tenant),
        with_keys(adapter.caller, keys),
        saver=saver,
        interactive=True,
        backend=adapter.sandbox_backend(
            unit,
            adapter.sandboxes.ref_of(unit, cfg.sandbox.provider)
            if adapter.sandboxes is not None and cfg.sandbox is not None
            else None,
        ),
    )
    address = replace(unit, address=unit.address + "/sub:" + name)
    identity = hash_canonical(cfg)
    tools = graph.builder.nodes["tools"].runnable.tools_by_name
    spec = SessionSpec(
        adapter.pin,
        address,
        generation,
        SessionRef(address, generation, {"thread_id": thread}),
        identity,
        hash_canonical(cfg.instruction_sections),
        hash_canonical(sorted(tools)),
        identity,
        None,
        None,
        None,
        (),
        graph,
    )
    config = config_for(thread)
    opening_id = f"mc:child:{name}:{number}"
    snap = await graph.aget_state(config)
    started = any(m.id == opening_id for m in snap.values.get("messages", []))
    run = RunContext(ctx, spec, adapter.custody, RunControl(), cfg, workspace_generation=thread)
    token = CURRENT_RUN.set(run)
    try:
        if not started or snap.next:
            inputs: dict[str, Any] | None = None
            if not started:
                # A relay starts a new generation under the same record address.
                # Its opening can include a summary absent from the earlier one.
                text = await child_opening(ctx, cfg, name, f"{opening_id}:{generation}", message)
                inputs = {"messages": [HumanMessage(id=opening_id, content=text)]}
                if graph.mc_backend is None and not snap.values.get("messages") and cfg.skills:
                    inputs["files"] = {
                        f"/skills/{skill.name}/{path}": {"content": content, "encoding": "utf-8"}
                        for skill in cfg.skills
                        for path, content in skill.files.items()
                    }
            while True:
                try:
                    await graph.ainvoke(inputs, config, control=run.control, durability="sync")
                    break
                except GraphDrained as error:
                    point = await graph.aget_state(config)
                    handle = point.config["configurable"]
                    await ctx.record.open_and_close(
                        "point",
                        ("", handle["checkpoint_id"]),
                        facts={
                            "kind": "provider_checkpoint",
                            "step": point.metadata["step"],
                            "handle": handle,
                            "snapshot": None,
                        },
                    )
                    await ctx.record.flush()
                    if error.reason == "relay":
                        relay = await ctx.record.entry("relay", (unit.attempt, generation))
                        if relay is None or not relay.body:
                            raise ValueError("Child relay has no recorded summary") from error
                        return "relay", relay.body.hash
                    if error.reason != "interrupted":
                        raise
                    run.control = RunControl()
                    inputs = None
        end = await graph.aget_state(config)
        last = end.values["messages"][-1]
        if isinstance(last, ToolMessage) and last.name == "subagent_ask_back":
            return "ask_back", str(last.text)
        return "report", str(last.text)
    finally:
        CURRENT_RUN.reset(token)
        await ctx.record.flush()
