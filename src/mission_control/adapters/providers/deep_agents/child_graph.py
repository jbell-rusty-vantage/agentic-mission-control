"""Build the named child graph from the admitted profile and inherited ceilings."""

from typing import Any, cast

from deepagents import FilesystemMiddleware
from deepagents.backends import StateBackend
from deepagents.middleware.skills import _parse_skill_metadata
from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import StructuredTool
from langgraph.prebuilt.tool_node import ToolCallRequest

from mission_control.application.ports.provider_port import DriveContext, ProviderRefused
from mission_control.domain.agents.agent_configuration import ChildProfile, EffectiveAgentConfig
from mission_control.domain.record.entry_types import Content, EntryActor
from mission_control.domain.sandbox.research_workspace import child_note
from mission_control.domain.surface.edge_types import TenantId

from .child_tools import subagent_ask_back
from .features import feature_middleware
from .kernel.budget_middleware import BudgetMiddleware
from .kernel.catalog_hooks import CatalogHooksMiddleware
from .kernel.command_boundary import CommandBoundaryMiddleware
from .kernel.hook_types import ModelHandler, ToolHandler, ToolResult
from .kernel.keeper_slot import KeeperSlotMiddleware
from .kernel.recorder import RecorderMiddleware
from .mapper import StreamMapper
from .mcp_tools import mcp_tools
from .run_context import CURRENT_RUN


def _skill_index(cfg: EffectiveAgentConfig, profile: ChildProfile) -> str:
    # A native child's backend can list every skill placed for the parent. Use only
    # this profile's sealed bytes and the pinned SDK's usual frontmatter parser.
    granted = {ref for ref in profile.capabilities if ref.startswith("skill:")}
    if granted != {skill.ref for skill in cfg.skills}:
        raise ProviderRefused("CONFIGURATION_CHANGED", "skill")
    if not granted:
        return ""
    lines = ["Available skills (read the indicated SKILL.md for full instructions):"]
    for skill in cfg.skills:
        path = f"/skills/{skill.name}/SKILL.md"
        metadata = _parse_skill_metadata(skill.files.get("SKILL.md", ""), path, skill.name)
        if not metadata or metadata["name"] != skill.name:
            raise ProviderRefused("CONFIGURATION_CHANGED", "skill")
        lines.append(f"- {skill.name}: {metadata['description']}\n  Read `{path}`")
    return "\n".join(lines)


async def child_opening(
    ctx: DriveContext, cfg: EffectiveAgentConfig, name: str, identity: str, assignment: str
) -> str:
    """Record the assignment and workspace note sent to this invocation."""
    text = "\n\n".join(filter(None, (assignment, child_note(cfg, name))))
    await ctx.record.open_and_close(
        "message",
        (identity,),
        facts={"message_id": identity, "role": "system", "chars": len(text)},
        actor=EntryActor("engine", None),
        body=Content(text.encode(), "text/plain"),
    )
    return text


class ChildRecordMiddleware(AgentMiddleware):
    """Write child replies and dispatched tools through the child's scoped sink.

    Native children share the parent's stream and can reuse its call IDs.
    Async children invoke their graph without a parent stream.
    """

    def __init__(self, cfg: EffectiveAgentConfig) -> None:
        self.skills = cfg.skills

    async def awrap_model_call(
        self, request: ModelRequest[Any], handler: ModelHandler
    ) -> ModelResponse[Any]:
        """Keep the same visible message and reasoning separation as the stage."""
        response = await handler(request)
        mapper = StreamMapper(CURRENT_RUN.get().ctx.record)
        for message in response.result:
            if isinstance(message, AIMessage) and message.id:
                await mapper.open_message(message.id)
                await mapper.close_message(message)
        return response

    async def awrap_tool_call(self, request: ToolCallRequest, handler: ToolHandler) -> ToolResult:
        """Keep tool bodies and skill read receipts under this child's address."""
        run = CURRENT_RUN.get()
        mapper = StreamMapper(run.ctx.record, skills=self.skills)
        backend = getattr(run.spec.native, "mc_backend", None)
        if backend is not None:
            mapper.sandbox = backend.id
        await mapper.pending_call(request.tool_call, registered=request.tool is not None)
        result = await handler(request)
        if isinstance(result, ToolMessage):
            messages = [result]
        elif isinstance(result.update, dict):
            messages = result.update.get("messages", [])
        else:
            messages = []
        for message in messages:
            if isinstance(message, ToolMessage):
                await mapper.close_tool(message)
        return result


def build_child(
    cfg: EffectiveAgentConfig,
    model: Any,
    profile: ChildProfile,
    tenant: TenantId,
    caller: Any,
    *,
    saver: Any = None,
    interactive: bool = False,
    backend: Any = None,
) -> Any:
    """Build one child graph for a named roster profile, with its own skill index."""
    instructions = (
        "\n\n".join(part.text for part in cfg.instruction_sections) or profile.description
    )
    index = _skill_index(cfg, profile)
    if index:
        instructions += "\n\n" + index
    filesystem = FilesystemMiddleware(
        backend=backend if backend is not None else StateBackend(),
        tool_token_limit_before_evict=(cfg.window.offload_size if cfg.window else 20000),
        human_message_token_limit_before_evict=None,
    )
    tools = list(mcp_tools(tenant, cfg.mcp_servers, caller))
    if interactive:
        tools.append(StructuredTool.from_function(coroutine=subagent_ask_back, return_direct=True))
    graph = create_agent(
        model,
        tools=tools,
        system_prompt=instructions,
        middleware=[
            cast(AgentMiddleware, filesystem),
            CommandBoundaryMiddleware(),
            KeeperSlotMiddleware(),
            RecorderMiddleware(),
            ChildRecordMiddleware(cfg),
            BudgetMiddleware(),
            *([CatalogHooksMiddleware(cfg.hooks)] if cfg.hooks else []),
            *(feature_middleware(feature) for feature in cfg.features),
        ],
        checkpointer=saver,
        name=profile.name,
    )
    graph.__dict__["mc_model"] = model
    # Command attachments and read receipts must use the very same backend
    # as read_file. An in-memory files channel exists only for historical plans.
    graph.__dict__["mc_backend"] = backend
    return graph
