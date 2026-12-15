"""GH-200: a roster subagent runs on its profile's own model, in the released Deep Agents graph,
and the session recorder names that model on the child's model calls."""

import asyncio
import logging
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

from tests.conformance.agent_configuration import catalog_item
from tests.conformance.providers.test_scripted_submission import case, submit

from mission_control.application.engine.session_collaborators import EntrySubmitDesk
from mission_control.application.record.session_recorder import SessionRecorder
from mission_control.domain.agents.agent_configuration import ChildProfile
from mission_control.domain.record.redaction import RedactionPatterns

CHILD = catalog_item(
    "model:reader@1",
    {
        "kind": "scripted",
        "model_name": "reader-scripted",
        "scripts": {
            "reader": {
                "replies": [{"text": "Read.", "usage": {"input_tokens": 7, "output_tokens": 3}}],
                "when_exhausted": "stop",
            }
        },
    },
)
TASK = {"tool_calls": [{"name": "task", "args": {"subagent_type": "reader", "description": "Go"}}]}


class Broker:
    """The child broker's three calls the native `task` makes, over the session's own recorder."""

    def __init__(self, c):
        self.case = c

    @asynccontextmanager
    async def tool_slot(self, waiting):
        yield

    async def invoke(self, actor, call, verb, args):
        if verb == "native_spawn":
            return {"name": "reader", "address": "scan/sub:reader", "thread_id": "child"}
        return {}

    def scope(self, name, cfg):
        sink = SessionRecorder(
            self.case.rows,
            self.case.custody,
            RedactionPatterns("", ()),
            lambda: datetime.now(UTC),
            logging.getLogger(),
        ).sink(self.case.unit, 1, sub="sub:" + name, provider=cfg.provider)
        return SimpleNamespace(
            **{**vars(self.case.ctx), "record": sink, "outputs": EntrySubmitDesk(cfg, set())}
        )


def test_a_roster_subagent_runs_and_is_recorded_on_its_own_model():
    c = case([TASK, submit()])
    profile = ChildProfile("reader", "Reads.", "shared", "agent_profile:reader@1", "pin", (), ())
    c.cfg = replace(c.cfg, roster=(replace(profile, model=CHILD),))
    c.ctx.broker = Broker(c)
    spec = asyncio.run(c.adapter.materialize(c.cfg, c.comp, None, c.unit, 1))
    child_cfg, child_graph = spec.native.mc_children["reader"]
    assert child_cfg.model == CHILD and child_graph.mc_model.model_name == "reader-scripted"
    assert spec.native.mc_model.model_name == "scripted"
    delivery = asyncio.run(c.adapter.deliver(spec, c.plan))
    c.ctx.delivery = delivery.document
    asyncio.run(c.adapter.drive(spec.ref, spec, c.ctx))
    calls = [op for op in c.rows.ops if op["op"] == "open" and op["kind"] == "model_call"]
    models = [call["facts"]["model"] for call in calls]
    assert models.count("model:reader@1") == 1, models
    assert set(models) == {"model:default@1", "model:reader@1"}, models
