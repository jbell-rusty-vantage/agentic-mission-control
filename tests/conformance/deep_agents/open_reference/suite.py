"""Read a bounded page through a session grant and refuse out-of-scope or invalid reads."""

import json
from unittest.mock import patch

from tests.conformance.deep_agents.case_sets import input_entry, tool

from mission_control.adapters.providers.deep_agents.scripted_model import ScriptedChatModel
from mission_control.domain.engine.canonical_json import hash_bytes


async def verify(fixture, first, exercise):
    payload = b"only this exact reference carries the granted bytes"
    entry = await input_entry(fixture, "score", payload, "reference")
    script = [
        tool("open_reference", reference="another-session"),
        tool("open_reference", reference="<from-opening>", offset=0, limit=8193),
        tool("open_reference", reference="<from-opening>", offset=5, limit=4),
        {"text": "read"},
    ]
    original = ScriptedChatModel.reply

    def resolve(model, messages):
        number, reply = original(model, messages)
        if reply.tool_calls and reply.tool_calls[0].args.get("reference") == "<from-opening>":
            opening = next(m for m in messages if m.type == "human").text
            path = opening.removeprefix("Reference score: ").split()[0]
            call = reply.tool_calls[0]
            reply = reply.model_copy(
                update={
                    "tool_calls": [
                        call.model_copy(update={"args": {**call.args, "reference": path}})
                    ]
                }
            )
        return number, reply

    with patch.object(ScriptedChatModel, "reply", resolve):
        _, rows, document, state = await exercise(
            "open_reference",
            "granted_page_and_refusals",
            fixture,
            first + 119,
            entries=(entry,),
            verified_delivery=True,
            replies=script,
        )
    result = [m for m in state.values["messages"] if m.type == "tool"]
    assert [m.status for m in result] == ["error", "error", "success"]
    page = json.loads(result[-1].content)
    assert page == {
        "content": "this",
        "encoding": "utf-8",
        "offset": 5,
        "size": len(payload),
        "returned": 4,
        "hash": hash_bytes(payload),
    }
    (opened,) = [r for r in rows if r.kind == "input_opened"]
    (placed,) = [r for r in rows if r.kind == "plan_delivered"]
    assert opened.position > placed.position
    assert opened.facts["path"] == document["items"][0]["path"]
    assert opened.facts["hash"] == page["hash"]
    assert opened.facts["call_id"] == result[-1].tool_call_id
    return {
        "refused": 2,
        "opened": 1,
        "offset": 5,
        "size": len(payload),
        "content_hash": page["hash"],
        "page_hash": hash_bytes(b"this"),
    }
