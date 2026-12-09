"""Defect: a scripted reply must stay stable across retries and process restarts."""

import asyncio
import json
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, message_chunk_to_message

from mission_control.adapters.providers.deep_agents import model_factory as model_factory_module
from mission_control.adapters.providers.deep_agents import scripted_model
from mission_control.adapters.providers.deep_agents.model_factory import (
    ModelSettings,
    model_factory,
)
from mission_control.application.ports.provider_port import ProviderRefused


@pytest.mark.parametrize(
    "path", sorted(Path(__file__).with_name("cases").rglob("*.json")), ids=lambda p: p.stem
)
def test_case(path, monkeypatch):
    case = json.loads(path.read_bytes())
    monkeypatch.setattr(model_factory_module, "SETTINGS", ModelSettings())
    monkeypatch.setattr(
        scripted_model, "get_config", lambda: {"configurable": {"thread_id": "thread-1"}}
    )

    def check():
        monkeypatch.setattr(model_factory_module, "SETTINGS", ModelSettings())
        body = case["body"]
        if body.get("kind") in ("vendor", "gateway"):
            body = {**body, "key": "model_key"}
        model = model_factory(
            body, "scan", case.get("production", False), keys={"model_key": "synthetic-test-key"}
        )
        if "vendor_name" in case:
            try:
                assert (
                    model.model_name == case["vendor_name"]
                    and model._get_ls_params()["ls_provider"] == "mission_control"
                )
                if "base_url" in case:
                    assert str(model.root_async_client.base_url) == case["base_url"]
            finally:
                model.root_client.close()
                asyncio.run(model.root_async_client.close())
            return
        if "passing" in case:
            from mission_control.adapters.providers.deep_agents.fault_table import PASSING_FAULTS

            for thread in ("one", "two"):
                monkeypatch.setattr(
                    scripted_model,
                    "get_config",
                    lambda t=thread: {"configurable": {"thread_id": t}},
                )
                for _ in range(2):
                    with pytest.raises(PASSING_FAULTS) as raised:
                        list(model._chunks([]))
                    assert type(raised.value).__name__ == case["passing"]
                assert model._chunks([]).__next__().text == "done"
            return
        if "end" in case:
            from tests.conformance.providers.test_scripted_submission import case as session_case
            from tests.conformance.providers.test_scripted_submission import drive

            c = session_case([], body=case["body"])
            _, result = asyncio.run(drive(c))
            assert result.end == case["end"]
            return
        if "defaults" in case:
            reply = model.script.replies[0]
            assert [
                reply.usage.input_tokens,
                reply.usage.output_tokens,
                reply.times,
                model.script.when_exhausted,
            ] == case["defaults"]
            return
        if "model_name" in case:
            assert (
                model.model_name == case["model_name"]
                and model._get_ls_params()["ls_provider"] == "mission_control"
            )
            return
        messages = [AIMessage(content="previous") for _ in range(case["prior"])]

        async def stream():
            return [chunk.message async for chunk in model._astream(messages)]

        chunks = asyncio.run(stream())
        assert chunks == asyncio.run(stream())
        expect = case["expected"]
        assert {chunk.id for chunk in chunks} == {expect["id"]}
        assert "".join(chunk.text for chunk in chunks) == expect["text"]
        assert [call["id"] for chunk in chunks for call in chunk.tool_call_chunks] == expect[
            "calls"
        ]
        assert chunks[-1].response_metadata["normalized_finish_reason"] == expect["finish"]
        if "tool_calls" in expect:
            calls = [call for chunk in chunks for call in chunk.tool_call_chunks]
            assert [(c["index"], c["id"], c["name"], json.loads(c["args"])) for c in calls] == [
                (index, call["id"], call["name"], call["args"])
                for index, call in enumerate(expect["tool_calls"])
            ]
            assembled = chunks[0]
            for chunk in chunks[1:]:
                assembled += chunk
            input_tokens, output_tokens = expect["usage"]
            final = AIMessage(
                id=expect["id"],
                content=expect["text"],
                tool_calls=expect["tool_calls"],
                response_metadata={"normalized_finish_reason": expect["finish"]},
                usage_metadata={
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "total_tokens": input_tokens + output_tokens,
                },
            )
            assert message_chunk_to_message(assembled) == final
            assert model._generate(messages).generations[0].message == final
        if "chunks" in expect:
            assert [chunk.text for chunk in chunks if chunk.text] == expect["chunks"]
            assert [
                chunks[-1].usage_metadata[k] for k in ("input_tokens", "output_tokens")
            ] == expect["usage"]

    if "refused" in case:
        with pytest.raises(ProviderRefused) as err:
            check()
        assert [err.value.code, err.value.reason] == case["refused"]
    else:
        check()
