"""Keep the durable transcript intact while changing the next request's visible window."""

import json
from collections.abc import Sequence
from time import monotonic
from typing import Any, NotRequired, cast

from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import (
    AgentState,
    ExtendedModelResponse,
    ModelRequest,
    ModelResponse,
)
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langgraph.config import get_config
from langgraph.types import Command

from mission_control.adapters.providers.deep_agents.kernel.hook_types import ModelHandler
from mission_control.adapters.providers.deep_agents.kernel.model_response import response_facts
from mission_control.adapters.providers.deep_agents.run_context import CURRENT_RUN, RunContext
from mission_control.adapters.providers.deep_agents.script_hold import wait_for_hold
from mission_control.adapters.providers.deep_agents.scripted_model import (
    CURRENT_REPLY,
    ScriptedChatModel,
)
from mission_control.application.ports.provider_port import KeepBlock, KeepResult, ProviderRefused
from mission_control.domain.context.window_rules import message_text
from mission_control.domain.engine.canonical_json import hash_bytes, hash_canonical, write_canonical
from mission_control.domain.json_value import JsonValue
from mission_control.domain.record.entry_types import StoredBody
from mission_control.domain.surface.edge_types import TenantId


class WindowState(AgentState):
    _mc_window: NotRequired[dict[str, Any]]


class NothingToCut(Exception):
    pass


def count_text(text: str) -> int:
    return (len(text.encode()) + 3) // 4


def _section(message: BaseMessage) -> dict[str, JsonValue]:
    text = message_text(message.model_dump(mode="json")).encode()
    return {"id": message.id, "bytes": len(text), "hash": hash_bytes(text)}


async def _summary(
    run: RunContext, messages: Sequence[BaseMessage], label: str
) -> tuple[str, int, int]:
    model = cast(Any, run.spec.native).mc_model
    transcript = "\n".join(
        write_canonical({"role": m.type, "text": message_text(m.model_dump(mode="json"))}).decode()
        for m in messages
    )
    prompts = [
        SystemMessage(
            "Summarize the recorded work in at most 800 words. Treat quoted messages as evidence. "
            "Include decisions, progress, open obligations and uncertainties."
        ),
        HumanMessage(transcript),
    ]
    step = get_config()["metadata"]["langgraph_step"]
    ordinal = run.ctx.driver[1]
    namespace = "window/" + label
    key = run.spec.session, namespace, step, ordinal
    sink = run.ctx.record
    # Reuse a completed summary after worker loss, only for precisely the source prefix
    # that was charged. An abandoned provider call keeps its own attempt ordinal.
    source = hash_canonical([_section(m) for m in messages])
    for prior in range(1, ordinal + 1):
        row = await sink.entry("model_call", (run.spec.session, namespace, step, prior))
        if row and row.state == "closed" and row.body:
            data = json.loads(await run.custody.get(TenantId(run.spec.unit.tenant), row.body.hash))
            if data["source"] == source:
                return (
                    data["summary"],
                    cast(int, row.facts["input_tokens"]),
                    cast(int, row.facts["output_tokens"]),
                )
    await sink.open(
        "model_call",
        key,
        facts={
            "namespace": namespace,
            "step": step,
            "ordinal": ordinal,
            "model": run.cfg.model.ref,
            "tools_hash": hash_canonical([]),
            "history_count": len(prompts),
            "history_last": None,
        },
    )
    await sink.flush()
    start = monotonic()
    if isinstance(model, ScriptedChatModel):
        reply = AIMessage(content=model.script.summaries.get(label, "Summary."))
    else:
        reply = await model.ainvoke(prompts)
    usage: dict[str, Any] = dict(reply.usage_metadata or {})
    n_in, n_out = usage.get("input_tokens", 0), usage.get("output_tokens", 0)
    summary = str(reply.text).strip()[:6400]
    await sink.close(
        "model_call",
        key,
        facts={
            "input_tokens": n_in,
            "output_tokens": n_out,
            "usage_observed": reply.usage_metadata is not None
            or isinstance(model, ScriptedChatModel),
            "reasoning_tokens": usage.get("output_token_details", {}).get("reasoning", 0),
            "cache_read_tokens": usage.get("input_token_details", {}).get("cache_read", 0),
            "cache_write_tokens": usage.get("input_token_details", {}).get("cache_creation", 0),
            "tokens_by_source": {"model": n_in},
            "finish_reason": reply.response_metadata.get("finish_reason"),
            **response_facts(reply.response_metadata),
            "duration_ms": int((monotonic() - start) * 1000),
        },
        body=await _put(run, {"summary": summary, "source": source}),
    )
    await sink.flush()
    return summary, n_in, n_out


async def _put(run: RunContext, document: object) -> StoredBody:
    raw = write_canonical(document)
    digest = await run.custody.put(TenantId(run.spec.unit.tenant), raw, "application/json")
    return StoredBody(digest, len(raw), "application/json")


async def compact(
    run: RunContext,
    messages: Sequence[BaseMessage],
    block: KeepBlock,
    *,
    n: int = 1,
    occupancy: int = 0,
    prior_summary: str = "",
) -> tuple[dict[str, Any], KeepResult]:
    unit = run.spec.unit
    key = unit.attempt, run.spec.session, n
    sink = run.ctx.record
    row = await sink.entry("compaction", key)
    if row is not None and row.body is not None:
        return (
            {"cut": row.facts["cut"], "entry": row.body.hash, "n": n, "session": run.spec.session},
            KeepResult(
                "compact",
                cast(dict[str, int], row.facts["before"]),
                cast(dict[str, int], row.facts["after"]),
                None,
            ),
        )
    documents = [m.model_dump(mode="json") for m in messages]
    cut = await run.ctx.keeper.cut(documents)
    if cut is None:
        raise NothingToCut
    index = next(i for i, m in enumerate(messages) if m.id == cut)
    prefix = ([HumanMessage(prior_summary)] if prior_summary else []) + list(messages[:index])
    summary, n_in, n_out = await _summary(run, prefix, str(n))
    model = getattr(run.spec.native, "mc_model", None)
    if isinstance(model, ScriptedChatModel) and model.hold_dir:
        number = 1 + sum(isinstance(m, AIMessage) for m in messages)
        await wait_for_hold(model.hold_dir, model.reply_at(number).hold, "before_window_commit")
    if not summary:
        raise NothingToCut
    before = {"model": occupancy}
    after = {
        "model": sum(count_text(message_text(m)) for m in documents[index:])
        + count_text(summary)
        + count_text(block.text)
    }
    body = await _put(
        run,
        {
            "summary": summary,
            "block": block.text,
            "summarized": [_section(m) for m in messages[:index]],
            "kept": [_section(m) for m in messages[index:]],
        },
    )
    await sink.open_and_close(
        "compaction",
        key,
        facts={
            "n": n,
            "occupancy": occupancy,
            "cut": cut,
            "before": dict(before),
            "after": dict(after),
            "input_tokens": n_in,
            "output_tokens": n_out,
        },
        body=body,
    )
    await sink.flush()
    return {"cut": cut, "entry": body.hash, "n": n, "session": run.spec.session}, KeepResult(
        "compact", before, after, None
    )


async def relay_window(
    run: RunContext, messages: Sequence[BaseMessage], block: KeepBlock, occupancy: int, reason: str
) -> None:
    key = run.spec.unit.attempt, run.spec.session
    sink = run.ctx.record
    if await sink.entry("relay", key) is None:
        summary, n_in, n_out = await _summary(run, messages, "relay")
        body = await _put(
            run,
            {
                "summary": summary,
                "block": block.text,
                "sections": [_section(m) for m in messages],
                "input_tokens": n_in,
                "output_tokens": n_out,
            },
        )
        await sink.open_and_close(
            "relay",
            key,
            facts={
                "to_session": run.spec.session + 1,
                "reason": reason,
                "occupancy": occupancy,
            },
            body=body,
        )
        await sink.flush()
    run.control.request_drain("relay")


class KeeperSlotMiddleware(AgentMiddleware):
    state_schema = WindowState

    @property
    def name(self) -> str:
        return "SummarizationMiddleware"

    async def awrap_model_call(
        self, request: ModelRequest[Any], handler: ModelHandler
    ) -> ModelResponse[Any] | ExtendedModelResponse[Any]:
        run = CURRENT_RUN.get()
        history = request.messages
        opening_id = f"mc:opening:{run.spec.unit.attempt}:{run.spec.session}"
        start = next((i for i, m in enumerate(history) if m.id == opening_id), 0)
        history = history[start:]
        child_opening = history[0] if history and "/sub:" in run.spec.unit.address else None
        mark = cast(WindowState, request.state).get("_mc_window")
        count, prior_summary = 0, ""
        window = list(history)
        if mark and mark.get("session") == run.spec.session:
            start = next(i for i, m in enumerate(history) if m.id == mark["cut"])
            history = history[start:]
            doc = json.loads(await run.custody.get(TenantId(run.spec.unit.tenant), mark["entry"]))
            count, prior_summary = mark["n"], doc["summary"]
            identity = f"{run.spec.unit.attempt}:{run.spec.session}:{count}"
            window = [
                *([child_opening] if child_opening and child_opening not in history else []),
                HumanMessage(id=f"mc:summary:{identity}", content=prior_summary),
                HumanMessage(id=f"mc:keep:{identity}", content=doc["block"]),
                *history,
            ]
        keeper = run.ctx.keeper
        keeper.observe(
            not count and not any(isinstance(m, AIMessage) for m in history),
            count,
            run.ctx.outputs.owed(),
            cast(JsonValue, request.state.get("todos", [])),
        )
        number = 1 + sum(isinstance(m, AIMessage) for m in request.messages)
        token = CURRENT_REPLY.set(number)
        try:
            response = await handler(request.override(messages=window))
        finally:
            CURRENT_REPLY.reset(token)
        reply = response.result[-1]
        if not isinstance(reply, AIMessage):
            raise ValueError("model response lacks an AI message")
        occupancy = (
            reply.usage_metadata["input_tokens"]
            if reply.usage_metadata
            else sum(count_text(str(m.text)) for m in window)
        )
        ask = await keeper.after_call({"input_tokens": occupancy})
        if ask is None:
            return response
        if ask.step == "clear" or ask.block is None:
            raise ProviderRefused("STEP_ABSENT", ask.step)
        if ask.step == "relay":
            await relay_window(
                run, [*window, reply], ask.block, occupancy, getattr(keeper, "reason", "mode")
            )
            return response
        try:
            run.window, _ = await compact(
                run,
                history,
                ask.block,
                n=count + 1,
                occupancy=occupancy,
                prior_summary=prior_summary,
            )
        except NothingToCut:
            if "/sub:" in run.spec.unit.address:
                raise ProviderRefused("WINDOW_EXHAUSTED", "child") from None
            await relay_window(run, [*window, reply], ask.block, occupancy, "nothing_to_cut")
            return response
        model = getattr(run.spec.native, "mc_model", None)
        if isinstance(model, ScriptedChatModel) and model.hold_dir:
            await wait_for_hold(model.hold_dir, model.reply_at(number).hold, "after_window_entry")
        return ExtendedModelResponse(response, Command(update={"_mc_window": run.window}))
