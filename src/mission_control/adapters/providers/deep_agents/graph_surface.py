"""Read the hooks actually bound by the pinned LangChain graph factory."""

import inspect
from collections.abc import Callable
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import AgentState, InputAgentState, OutputAgentState
from langgraph._internal._runnable import RunnableCallable
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import ToolNode

from mission_control.application.ports.provider_port import ProviderRefused

# The graph `create_deep_agent` returns with no response format and no context schema.
type DeepAgentGraph = CompiledStateGraph[AgentState, None, InputAgentState, OutputAgentState]


def _names(handler: Callable[..., Any] | None) -> list[str]:
    if handler is None:
        return []
    original = inspect.unwrap(handler)
    if inspect.ismethod(original):
        if not isinstance(original.__self__, AgentMiddleware):
            raise ProviderRefused("PROVIDER_DRIFT", "stack")
        return [original.__self__.name]
    closure = inspect.getclosurevars(original).nonlocals
    if "outer" in closure and "inner" in closure:
        return [*_names(closure["outer"]), *_names(closure["inner"])]
    for value in closure.values():
        if callable(value):
            bound = inspect.unwrap(value)
            if inspect.ismethod(bound) and hasattr(bound.__self__, "name"):
                return [bound.__self__.name]
    raise ProviderRefused("PROVIDER_DRIFT", "stack")


def check_stack(graph: DeepAgentGraph, expected: list[str]) -> list[str]:
    nodes = graph.builder.nodes
    node_names = list(dict.fromkeys(name.split(".")[0] for name in nodes if "." in name))
    model_node = nodes["model"].runnable
    tool_node = nodes["tools"].runnable
    if (
        not isinstance(model_node, RunnableCallable)
        or model_node.afunc is None
        or not isinstance(tool_node, ToolNode)
    ):
        raise ProviderRefused("PROVIDER_DRIFT", "stack")
    model = inspect.getclosurevars(model_node.afunc).nonlocals
    paths = [
        node_names,
        _names(model["awrap_model_call_handler"]),
        _names(tool_node._awrap_tool_call),
    ]
    actual = set().union(*paths)
    if actual != set(expected) or any(
        [name for name in expected if name in path] != path for path in paths
    ):
        error = ProviderRefused("PROVIDER_DRIFT", "stack")
        error.add_note(f"Installed graph node, model and tool hook paths: {paths}")
        raise error
    return expected
