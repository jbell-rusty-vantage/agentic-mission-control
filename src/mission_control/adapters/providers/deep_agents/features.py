"""Build only the LangChain middleware named by a sealed provider feature."""

from typing import Any, Literal, cast

from langchain.agents.middleware import (
    AgentMiddleware,
    ModelCallLimitMiddleware,
    TodoListMiddleware,
    ToolCallLimitMiddleware,
)

from mission_control.domain.agents.agent_configuration import ConfigFeature


def feature_middleware(feature: ConfigFeature) -> AgentMiddleware[Any, Any]:
    if feature.key == "todo_list":
        return TodoListMiddleware()
    thread = cast(int | None, feature.params.get("thread_limit"))
    run = cast(int | None, feature.params.get("run_limit"))
    if feature.key == "model_call_limit":
        return ModelCallLimitMiddleware(thread_limit=thread, run_limit=run, exit_behavior="end")
    if feature.key == "tool_call_limit":
        return ToolCallLimitMiddleware(
            thread_limit=thread,
            run_limit=run,
            tool_name=cast(str | None, feature.params.get("tool_name")),
            exit_behavior=cast(
                Literal["continue", "end"], feature.params.get("exit_behavior", "continue")
            ),
        )
    raise ValueError(f"unrecognized sealed provider feature {feature.key!r}")
