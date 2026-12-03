"""SDK callback signatures shared by the asynchronous kernel hooks."""

from collections.abc import Awaitable, Callable
from typing import Any

from langchain.agents.middleware.types import ModelRequest, ModelResponse
from langchain_core.messages import ToolMessage
from langgraph.prebuilt.tool_node import ToolCallRequest
from langgraph.types import Command

type ModelHandler = Callable[[ModelRequest[Any]], Awaitable[ModelResponse[Any]]]
type ToolResult = ToolMessage | Command[Any]
type ToolHandler = Callable[[ToolCallRequest], Awaitable[ToolResult]]
