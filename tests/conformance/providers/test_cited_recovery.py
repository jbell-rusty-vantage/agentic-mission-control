"""A citation is backed by the redacted page the reader actually received."""

import json
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest
from tests.conformance.providers.test_scripted_submission import case

from mission_control.application.engine.cited_handoff import sealed_view
from mission_control.application.ports.provider_port import ProviderRefused
from mission_control.domain.agents.agent_configuration import (
    ChildProfile,
    ConfigFeature,
    child_configuration,
)
from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control.domain.engine.sealed_plan import (
    HandoffGrant,
    PlanEntry,
    PlanSource,
    SealedPlan,
)
from mission_control.domain.engine.unit_wire import UnitRef
from mission_control.domain.record.redaction import RedactionPatterns


class Transcript:
    def __init__(self):
        self.unit = UnitRef(uuid4(), "app", uuid4(), "writer", 1)
        self.patterns = RedactionPatterns("proof", (), ("private-key",))
        self.port = self
        self.rows = []
        source = PlanSource(
            "research.report",
            "research",
            "accepted",
            "report",
            None,
            None,
            None,
            "inline",
            revision_id="edition",
            source_attempt=2,
        )
        self.plan = SealedPlan(
            "writer",
            1,
            (PlanEntry("report", "single", None, (source,)),),
            hash_bytes(b"plan"),
            handoff=HandoffGrant("reader", ("research",), 5, 4000),
        )

    async def view(self):
        return await sealed_view(self, self.unit, self.plan)

    async def revision_position(self, scope, run, unit, attempt, revision):
        assert (unit, attempt, revision) == ("research", 2, "edition")
        return 50

    async def unit_entries(self, scope, run, prefix, cursor, limit):
        return [
            row
            for row in self.rows
            if row.address.startswith(prefix + "/") and row.position > (cursor or 0)
        ][:limit]

    def append(self, pos, result, *, writer=False, offset=0, **changes):
        raw = json.dumps({"arguments": {"offset": offset}, "result": result}).encode()
        row = SimpleNamespace(
            kind="tool_call",
            state="closed",
            position=pos,
            seq=pos,
            data_class=None,
            terms=None,
            inline=raw,
            address="writer/attempt:1/session:1" if writer else "research/attempt:2/session:1",
            body=SimpleNamespace(state="present", hash=hash_bytes(raw), size=len(raw)),
            facts={"tool": "read_source_transcript" if writer else "mcp__research", "status": "ok"},
        )
        vars(row).update(changes)
        self.rows.append(row)
        return row


async def test_resume_matches_real_pages_and_only_grants_opened_entries():
    record = Transcript()
    record.append(1, "earlier", address="research/attempt:1/session:1")
    record.append(2, "sibling", address="parallel/attempt:2/session:1")
    record.append(3, "nested", address="research/attempt:2/session:1/sub:helper")
    record.append(4, "restricted", data_class="private")
    record.append(5, "licensed", terms={})
    for pos in range(6, 38):
        record.append(pos, "working", state="open")
    record.append(38, "found private-key")
    record.append(39, "other")
    record.append(40, "third")
    record.append(51, "future")
    initial = await record.view()
    assert len(initial.entries) == 3
    first = initial.page(0)
    assert "private-key" not in first
    assert json.loads(first)["next"] == 2
    record.append(60, first, writer=True)
    record.append(61, first, writer=True)
    resumed = await record.view()
    assert resumed.opened == {0, 1}
    assert resumed.page(0) == first
    note = {
        "sources": list(resumed.sources),
        "observations": [{"citations": [resumed.entries[2]["citation"]]}],
    }
    assert not resumed.valid(note)
    assert json.loads(resumed.page(2))["next"] is None
    assert resumed.valid(note)


@pytest.mark.parametrize("mutation", ["changed", "gap", "recipient", "bytes", "corrupt", "missing"])
async def test_refuse_a_changed_page_on_resume(mutation):
    record = Transcript()
    source = record.append(1, "pinned")
    record.append(2, "two")
    record.append(3, "three")
    view = await record.view()
    text = view.page(0)
    if mutation == "changed":
        text = text.replace("pinned", "other")
    if mutation == "recipient":
        text = text.replace("reader", "different")
    if mutation == "missing":
        source.body.state = "lost"
    if mutation == "bytes":
        source.inline += b" "
    writer = record.append(4, text, writer=True, offset=2 if mutation == "gap" else 0)
    if mutation == "corrupt":
        writer.inline += b" "
    with pytest.raises(ProviderRefused):
        await record.view()


def test_child_inherits_limits_without_new_tools_or_parent_obligations():
    profile = ChildProfile("reader", "Read", "shared", "reader@1", "pin", (), ())
    features = (
        ConfigFeature("model_call_limit", {"run_limit": 4}, "ModelCallLimitMiddleware"),
        ConfigFeature("tool_call_limit", {"run_limit": 2}, "ToolCallLimitMiddleware"),
        ConfigFeature("todo_list", {}, "TodoListMiddleware"),
    )
    parent = replace(case([]).cfg, features=features)
    child = child_configuration(parent, profile)
    assert child.features == features[:2]
    assert child.outputs == child.roster == child.instruction_sections == ()
