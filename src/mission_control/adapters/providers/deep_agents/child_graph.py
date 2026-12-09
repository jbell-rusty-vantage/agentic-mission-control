"""Build the named child graph from the admitted profile and inherited ceilings."""

from typing import Any, cast

from deepagents import FilesystemMiddleware
from deepagents.backends import StateBackend
from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware
from langchain_core.tools import StructuredTool

from mission_control.domain.agents.agent_configuration import ChildProfile, EffectiveAgentConfig
from mission_control.domain.surface.edge_types import TenantId

from .child_tools import subagent_ask_back
from .kernel.budget_middleware import BudgetMiddleware
from .kernel.catalog_hooks import CatalogHooksMiddleware
from .kernel.command_boundary import CommandBoundaryMiddleware
from .kernel.keeper_slot import KeeperSlotMiddleware
from .kernel.recorder import RecorderMiddleware
from .mcp_tools import mcp_tools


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
    instructions = (
        "\n\n".join(part.text for part in cfg.instruction_sections) or profile.description
    )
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
            BudgetMiddleware(),
            *([CatalogHooksMiddleware(cfg.hooks)] if cfg.hooks else []),
        ],
        checkpointer=saver,
        name=profile.name,
    )
    graph.__dict__["mc_model"] = model
    return graph
