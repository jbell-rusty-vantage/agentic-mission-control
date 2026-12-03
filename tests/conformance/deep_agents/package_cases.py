"""Package pins, checkpoint state channels and actual first-request window measurements."""

import json
from pathlib import Path
from unittest.mock import patch

from langchain_core.language_models import BaseChatModel
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import SecretStr

from mission_control.adapters.providers.conformance.session import verify_pins
from mission_control.adapters.providers.deep_agents import materializer
from mission_control.adapters.providers.deep_agents.checkpoint_store import config_for
from mission_control.adapters.providers.deep_agents.scripted_model import ScriptedChatModel
from mission_control.domain.engine.canonical_json import write_canonical

CHANNELS = {
    "__pregel_tasks",
    "__start__",
    "_blob_payloads",
    "_mc_window",
    "branch:to:CommandBoundaryMiddleware.before_model",
    "branch:to:PatchToolCallsMiddleware.before_agent",
    "branch:to:RecorderMiddleware.after_model",
    "branch:to:SubmitMiddleware.before_model",
    "branch:to:_ParentNotifierMiddleware.after_agent",
    "branch:to:model",
    "branch:to:tools",
    "files",
    "jump_to",
    "messages",
    "structured_response",
}


def check_value(value):
    assert not isinstance(value, (BaseChatModel, SecretStr))
    if isinstance(value, dict):
        for key, item in value.items():
            assert str(key).lower() not in {"api_key", "authorization", "openai_api_key"}
            check_value(item)
    elif isinstance(value, (tuple, list)):
        for item in value:
            check_value(item)
    elif hasattr(value, "model_dump"):
        check_value(value.model_dump())


async def verify_package(fixture, session, run_case):
    verify_pins(Path(materializer.__file__).parent)
    requests = []
    original = ScriptedChatModel._astream

    async def observe(self, messages, *args, **kwargs):
        system = [m.text.encode() for m in messages if m.type == "system"]
        assert len(system) == 1
        schemas = [convert_to_openai_tool(t) for t in kwargs["tools"] if t.name != "submit_output"]
        requests.append((system[0], len(write_canonical(schemas))))
        async for part in original(self, messages, *args, **kwargs):
            yield part

    with patch.object(ScriptedChatModel, "_astream", observe):
        spec, _, _, _ = await run_case(fixture, session, replies=[{"text": "ok"}])
    [(system, tools_size)] = requests
    standing = b"Use only the delivered sources."
    assert system == standing and tools_size > 0
    print(
        json.dumps(
            {
                "file_middleware_system_bytes": len(system) - len(standing),
                "package_tool_definition_bytes": tools_size,
            }
        )
    )

    assert set(spec.native.channels) == CHANNELS
    config = config_for(spec.ref.handle["thread_id"])
    points = [p async for p in spec.native.checkpointer.alist(config)]
    assert points
    for point in points:
        assert set(point.checkpoint["channel_values"]) <= CHANNELS
        check_value(point.checkpoint)
        check_value(point.pending_writes)
