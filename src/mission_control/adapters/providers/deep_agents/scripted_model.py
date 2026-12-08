"""Deterministic, streaming model used by local conformance and the step-two walk."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from contextvars import ContextVar
from typing import Any, Literal

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models.base import LangSmithParams, LanguageModelInput
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, message_chunk_to_message
from langchain_core.messages.ai import UsageMetadata
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.runnables import Runnable
from langchain_core.tools import BaseTool
from langgraph.config import get_config
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr

from mission_control.application.ports.provider_port import ProviderRefused
from mission_control.domain.json_value import JsonValue

SELF_TEST_BODY: dict[str, JsonValue] = {
    "kind": "scripted",
    "scripts": {"default": {"replies": [{"text": "Self-test."}], "when_exhausted": "stop"}},
}


class ScriptField(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ScriptCall(ScriptField):
    name: str
    args: dict[str, Any]


CURRENT_REPLY: ContextVar[int | None] = ContextVar("mc_scripted_reply", default=None)


class Hold(ScriptField):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    at: Literal[
        "before_model",
        "after_model",
        "before_tool",
        "after_tool",
        "after_run",
        "after_window_entry",
        "before_window_commit",
    ]
    tool: str | None = None


class Usage(ScriptField):
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cache_read_tokens: int = Field(default=0, ge=0)
    cache_write_tokens: int = Field(default=0, ge=0)

    def metadata(self) -> UsageMetadata:
        usage: UsageMetadata = {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "total_tokens": self.input_tokens + self.output_tokens,
        }
        if {"cache_read_tokens", "cache_write_tokens"} & self.model_fields_set:
            usage["input_token_details"] = {
                "cache_read": self.cache_read_tokens,
                "cache_creation": self.cache_write_tokens,
            }
        return usage


class Reply(ScriptField):
    text: str = ""
    tool_calls: list[ScriptCall] = Field(default_factory=list)
    usage: Usage = Field(default_factory=lambda: Usage(input_tokens=0, output_tokens=0))
    fault: Literal["rate_limit", "provider_error", "refusal", "cut_short"] | None = None
    times: int = Field(default=1, ge=1)
    hold: Hold | None = None


class Script(ScriptField):
    replies: list[Reply]
    summaries: dict[str, str] = Field(default_factory=dict)
    when_exhausted: Literal["fail", "repeat_last", "stop"] = "fail"


class ModelBody(ScriptField):
    kind: Literal["scripted"]
    model_name: str = "scripted"
    scripts: dict[str, Script]


class ScriptedRateLimit(Exception):
    pass


class ScriptedProviderError(Exception):
    pass


class ScriptedChatModel(BaseChatModel):
    script: Script
    model_name: str = "scripted"
    _tries: dict[tuple[str, int], int] = PrivateAttr(default_factory=dict)
    hold_dir: str | None = None

    @property
    def _llm_type(self) -> str:
        return "mission_control_scripted"

    def _get_ls_params(self, stop: list[str] | None = None, **kwargs: Any) -> LangSmithParams:
        return {
            **super()._get_ls_params(stop=stop, **kwargs),
            "ls_provider": "mission_control",
            "ls_model_name": self.model_name,
        }

    def bind_tools(
        self,
        tools: Sequence[dict[str, Any] | type | Callable[..., Any] | BaseTool],
        *,
        tool_choice: str | None = None,
        **kwargs: Any,
    ) -> Runnable[LanguageModelInput, AIMessage]:
        return self.bind(tools=tools, **kwargs)

    def reply(self, messages: Sequence[BaseMessage]) -> tuple[int, Reply]:
        number = CURRENT_REPLY.get() or 1 + sum(isinstance(m, AIMessage) for m in messages)
        return number, self.reply_at(number)

    def reply_at(self, number: int) -> Reply:
        if number <= len(self.script.replies):
            return self.script.replies[number - 1]
        if self.script.when_exhausted == "stop":
            return Reply()
        if self.script.when_exhausted == "repeat_last" and self.script.replies:
            return self.script.replies[-1]
        raise ProviderRefused("SCRIPT_EXHAUSTED")

    def _chunks(self, messages: list[BaseMessage]) -> Iterator[AIMessageChunk]:
        thread = get_config()["configurable"]["thread_id"]
        number, reply = self.reply(messages)
        key = thread, number
        if reply.fault in {"rate_limit", "provider_error"}:
            tries = self._tries.get(key, 0)
            if tries < reply.times:
                self._tries[key] = tries + 1
                if reply.fault == "rate_limit":
                    raise ScriptedRateLimit
                raise ScriptedProviderError
        msg_id = f"mc:reply:{thread}:{number}"
        if reply.fault == "refusal":
            yield AIMessageChunk(id=msg_id, content=[{"type": "refusal", "refusal": reply.text}])
        else:
            for start in range(0, len(reply.text), 16):
                yield AIMessageChunk(id=msg_id, content=reply.text[start : start + 16])
        for index, call in enumerate(reply.tool_calls):
            yield AIMessageChunk(
                id=msg_id,
                content="",
                tool_call_chunks=[
                    {
                        "name": call.name,
                        "args": json.dumps(call.args, ensure_ascii=False),
                        "index": index,
                        "id": f"call_{number}_{index}",
                    }
                ],
            )
        reason = (
            "length" if reply.fault == "cut_short" else "tool_calls" if reply.tool_calls else "stop"
        )
        yield AIMessageChunk(
            id=msg_id,
            content="",
            chunk_position="last",
            response_metadata={"normalized_finish_reason": reason},
            usage_metadata=reply.usage.metadata(),
        )

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        for chunk in self._chunks(messages):
            yield ChatGenerationChunk(message=chunk)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        chunks = iter(self._chunks(messages))
        reply = next(chunks)
        for chunk in chunks:
            reply += chunk
        return ChatResult(generations=[ChatGeneration(message=message_chunk_to_message(reply))])
