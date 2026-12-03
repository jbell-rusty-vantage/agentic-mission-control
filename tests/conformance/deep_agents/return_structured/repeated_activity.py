"""Restart a private work process after its real submit commits but before the graph sees it."""

import json
import os
from unittest.mock import patch

from temporalio import activity
from tests.conformance.deep_agents.cell_evidence import write_document

from mission_control.adapters.providers.deep_agents.kernel import submit

SUBMISSION_COMMITTED = 75


async def repeated_activity(original, adapter, ref, spec, ctx, receipt):
    execution = activity.info()
    assert execution.activity_type == "drive_session" and execution.attempt in (1, 2)
    path = receipt.with_suffix(".submitted.json")
    first = json.loads(path.read_bytes()) if execution.attempt == 2 else None
    if first:
        assert first["pid"] != os.getpid()
        assert first["activity"] == execution.activity_id
        assert first["workflow"] == execution.workflow_id
    native = submit.SubmitMiddleware._submit
    validate = submit.submit_value
    validated = []
    observed = {}

    async def validation(run, request, name, call_id, *args):
        validated.append(call_id)
        return await validate(run, request, name, call_id, *args)

    async def observe(middleware, request, handler):
        call = request.tool_call["id"]
        answer = await native(middleware, request, handler)
        (row,) = (await ctx.entries("output_submitted", [(call,)])).values()
        assert answer.content == "recorded" and row.state == "closed"
        assert row.facts["name"] == "sdks" and row.facts["facts"] == {"sdk_count": 1}
        stored = {
            "call": call,
            "reply": answer.content,
            "key": row.key,
            "hash": row.body.hash,
            "seq": row.seq,
            "position": row.position,
        }
        if first is None:
            assert validated == [call]
            write_document(
                path,
                {
                    "activity": execution.activity_id,
                    "workflow": execution.workflow_id,
                    "pid": os.getpid(),
                    "submission": stored,
                },
            )
            os._exit(SUBMISSION_COMMITTED)
        assert stored == first["submission"] and not validated
        observed.update(stored)
        return answer

    with (
        patch.object(submit, "submit_value", validation),
        patch.object(submit.SubmitMiddleware, "_submit", observe),
    ):
        result = await original(adapter, ref, spec, ctx)
    assert observed and result.end == "complete"
    return result, {
        "attempts": [1, execution.attempt],
        "call": observed["call"],
        "reply": observed["reply"],
        "entry_key": observed["key"],
        "output_hash": observed["hash"],
        "validations_on_retry": len(validated),
    }
