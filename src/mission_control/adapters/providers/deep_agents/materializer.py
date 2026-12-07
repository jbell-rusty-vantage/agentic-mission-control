"""Build the pinned graph, hash its actual tool schemas, and seal its placements."""

import json
import re
from pathlib import Path
from typing import cast

from deepagents import FilesystemMiddleware, create_deep_agent
from deepagents.backends import StateBackend
from langchain.agents.middleware import AgentMiddleware
from langgraph.prebuilt import ToolNode
from pydantic import BaseModel

from mission_control.adapters.postgres.scope import Scope
from mission_control.application.ports.provider_port import (
    Composition,
    PlacedItem,
    ProviderPin,
    ProviderRefused,
    SessionRef,
    SessionSpec,
)
from mission_control.application.ports.remote_server_port import RemoteToolCaller
from mission_control.domain.agents.agent_configuration import (
    EffectiveAgentConfig,
    WorkerConfiguration,
)
from mission_control.domain.agents.provider_features import PROVIDER_FEATURES
from mission_control.domain.catalog.catalog_items import parse_ref
from mission_control.domain.engine.canonical_json import hash_bytes, hash_canonical
from mission_control.domain.engine.unit_wire import UnitRef
from mission_control.domain.surface.edge_types import TenantId

from .checkpoint_store import CheckpointStore, thread_id
from .graph_surface import check_stack
from .kernel.budget_middleware import BudgetMiddleware
from .kernel.command_boundary import CommandBoundaryMiddleware
from .kernel.keeper_slot import KeeperSlotMiddleware
from .kernel.recorder import RecorderMiddleware
from .kernel.subagent_ceiling import SubagentCeilingMiddleware
from .kernel.submit import SubmitMiddleware
from .kernel.tool_approval import ToolApprovalMiddleware
from .mcp_tools import mcp_tools
from .model_factory import ModelCache, model_factory
from .script_hold import ScriptHoldMiddleware
from .scripted_model import ScriptedChatModel

REFERENCE = Path(__file__).with_name("reference")
KERNEL_ORDER = (
    "CommandBoundaryMiddleware",
    "RecorderMiddleware",
    "BudgetMiddleware",
    "ToolApprovalMiddleware",
    "SubagentCeilingMiddleware",
    "SubmitMiddleware",
)


def materialize(
    pin: ProviderPin,
    cfg: WorkerConfiguration,
    comp: Composition,
    unit: UnitRef,
    session: int,
    store: CheckpointStore,
    production: bool,
    vendor_models: ModelCache,
    caller: RemoteToolCaller | None = None,
) -> SessionSpec:
    model = model_factory(
        cfg.model.body, unit.address.rsplit("/", 1)[-1], production, vendor_models=vendor_models
    )
    backend = StateBackend()
    filesystem = FilesystemMiddleware(
        backend=backend,
        tool_token_limit_before_evict=comp.offload_size,
        human_message_token_limit_before_evict=None,
    )
    middlewares: list[AgentMiddleware] = [
        cast(AgentMiddleware, filesystem),
        KeeperSlotMiddleware(),
        CommandBoundaryMiddleware(),
        RecorderMiddleware(),
        BudgetMiddleware(),
        ToolApprovalMiddleware(),
        SubagentCeilingMiddleware(),
        SubmitMiddleware(cfg),
    ]
    if isinstance(model, ScriptedChatModel) and model.hold_dir:
        middlewares.append(ScriptHoldMiddleware(model))
    skills = cfg.skills if isinstance(cfg, EffectiveAgentConfig) else ()
    seen_skills: set[str] = set()
    for skill in skills:
        parts = parse_ref(skill.ref)
        if (
            parts is None
            or parts.moving
            or parts.kind != "skill"
            or parts.item != skill.name
            or skill.name in seen_skills
            or "SKILL.md" not in skill.files
            or any(
                segment in (".", "..") or not re.fullmatch(r"[A-Za-z0-9._-]+", segment)
                for path in skill.files
                for segment in path.split("/")
            )
        ):
            raise ProviderRefused("CONFIGURATION_CHANGED", "configuration")
        seen_skills.add(skill.name)
    servers = cfg.mcp_servers if isinstance(cfg, EffectiveAgentConfig) else ()
    features = cfg.features if isinstance(cfg, EffectiveAgentConfig) else ()
    hooks = cfg.hooks if isinstance(cfg, EffectiveAgentConfig) else ()
    if hooks:
        from .kernel.catalog_hooks import CatalogHooksMiddleware

        middlewares.append(CatalogHooksMiddleware(hooks))
    feature_tools: list[str] = []
    feature_hashes = {}
    if features:
        from .features import feature_middleware

        for feature in features:
            middleware = feature_middleware(feature)
            if middleware.name != feature.name:
                raise ProviderRefused("PROVIDER_DRIFT", "feature")
            middlewares.append(middleware)
            feature_hashes[feature.name] = hash_canonical(
                {"key": feature.key, "params": feature.params}
            )
            feature_tools.extend(PROVIDER_FEATURES["deep_agents"][feature.key].tools)
    remote_tools = mcp_tools(TenantId(unit.tenant), servers, caller)
    saver = store.for_session(
        Scope(TenantId(unit.tenant), unit.application),
        unit.run_id,
        unit.address,
        unit.attempt,
        session,
    )
    graph = create_deep_agent(
        model=model,
        system_prompt=comp.standing,
        middleware=middlewares,
        skills=["/skills/"] if skills else None,
        tools=remote_tools,
        subagents=None,
        backend=backend,
        checkpointer=saver,
        name=unit.address,
    )
    graph.__dict__["mc_model"] = model
    tools = cast(ToolNode, graph.builder.nodes["tools"].runnable).tools_by_name
    # The node registers execute for dispatch. The filesystem wrapper gates it on the backend.
    unavailable, _, _ = filesystem._unsupported_tools_and_execution_state(set(tools))
    tools = {name: tool for name, tool in tools.items() if name not in unavailable}
    expected_tools = json.loads((REFERENCE / "tools.json").read_text())
    if list(tools) != [
        n
        for name in expected_tools
        for n in (
            ["submit_output", *feature_tools, *(t.name for t in remote_tools), *comp.tools]
            if name == "<mission_control>"
            else [name]
        )
    ]:
        err = ProviderRefused("PROVIDER_DRIFT", "tools")
        err.add_note(f"Built tool names: {list(tools)}")
        raise err
    middleware_names = [
        n
        for name in json.loads((REFERENCE / "middleware.json").read_text())
        for n in (
            [
                *KERNEL_ORDER,
                *(
                    ["ScriptHoldMiddleware"]
                    if isinstance(model, ScriptedChatModel) and model.hold_dir
                    else []
                ),
                *(["CatalogHooksMiddleware"] if hooks else []),
                *(feature.name for feature in features),
            ]
            if name == "<mission_control>"
            else ["SummarizationMiddleware"]
            if name == "<window_keeper>"
            else (["SkillsMiddleware"] if skills else [])
            if name == "<skills>"
            else [name]
        )
    ]
    check_stack(graph, middleware_names)
    instruction_hash = hash_bytes(comp.standing.encode())
    tool_parts = [
        (
            name,
            hash_canonical(
                tool.tool_call_schema
                if isinstance(tool.tool_call_schema, dict)
                else cast(type[BaseModel], tool.tool_call_schema).model_json_schema()
            ),
        )
        for name, tool in tools.items()
    ]
    placements = (
        PlacedItem("instruction", "system_prompt", instruction_hash),
        *(PlacedItem("tool:" + name, "tools", digest) for name, digest in tool_parts),
        *(
            PlacedItem(
                "middleware:" + name, "middleware", feature_hashes.get(name, hash_canonical(name))
            )
            for name in middleware_names
        ),
        *(PlacedItem("hook:" + hook.ref, "middleware", hook.hash) for hook in hooks),
        *(PlacedItem("skill:" + skill.ref, "backend", skill.hash) for skill in skills),
        *(PlacedItem("mcp:" + server.ref, "tools", server.definitions_hash) for server in servers),
        PlacedItem("model", "model", hash_canonical(cfg.model.body)),
        PlacedItem("harness_profile", "harness_profile", hash_canonical("mission_control")),
        PlacedItem("backend", "backend", hash_canonical("StateBackend")),
    )
    ref = SessionRef(
        unit, session, {"thread_id": thread_id(unit.run_id, unit.address, unit.attempt, session)}
    )
    return SessionSpec(
        pin,
        unit,
        session,
        ref,
        hash_canonical(cfg),
        instruction_hash,
        hash_canonical(tool_parts),
        comp.hash,
        comp.window_trigger,
        comp.offload_size,
        None,
        placements,
        graph,
    )
