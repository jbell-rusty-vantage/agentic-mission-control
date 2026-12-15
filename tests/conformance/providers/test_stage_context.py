"""Exercise first-turn context and repair through the same adapter used by the worker."""

import asyncio
import base64
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest
from langchain_core.messages import ToolMessage
from langchain_core.tools import ToolException
from tests.conformance.providers.test_scripted_submission import case, drive, kinds, submit

from mission_control.adapters.providers.deep_agents.delivery import opening
from mission_control.adapters.providers.deep_agents.input_receipts import (
    first_gap,
    missing_open,
    observed_page,
    reference_page,
    reference_tool,
)
from mission_control.adapters.providers.deep_agents.kernel.submit import submit_tool
from mission_control.application.engine.session_collaborators import EntrySubmitDesk
from mission_control.application.ports.provider_port import ProviderRefused
from mission_control.domain.context.composition_stand_in import compose_step_two
from mission_control.domain.context.stage_brief import SOURCE_GUIDE_BYTES, _input_lines
from mission_control.domain.engine.canonical_json import encode_value, hash_bytes, hash_canonical
from mission_control.domain.engine.compiler.compile_types import (
    GraphBinding,
    GraphStage,
    LayerValues,
    ResolvedOutputContract,
)
from mission_control.domain.engine.compiler.manifest_types import NeedDecl
from mission_control.domain.engine.scheduler.activation import Incoming
from mission_control.domain.engine.scheduler.decisions import Admit
from mission_control.domain.engine.scheduler.state import AcceptedHeadView
from mission_control.domain.engine.sealed_plan import seal_plan
from mission_control.domain.engine.unit_wire import SealedPlanRow

V1 = {"facets": {"subject_entity": "sdk"}, "assertions": ["A1"]}
V2 = {
    "facets": {"topic": "sdk"},
    "assertions": ["A1"],
    "evidence": [{"assertion": "A1", "span": "S1"}],
}


def configured(replies, version):
    fixture = case(replies)
    registration = {
        "content_type": f"ai-engineer:evidence_report@{version}",
        "required_facets": ["topic" if version == 2 else "subject_entity"],
        "audience": "named_judges",
        "target": "effect:private-target@1",
    }
    output = replace(fixture.cfg.outputs[0], candidate_registration=registration)
    fixture.cfg = replace(fixture.cfg, outputs=(output,))
    fixture.ctx.outputs = EntrySubmitDesk(fixture.cfg, set())
    return fixture


def stage(address, bindings=(), outputs=()):
    return GraphStage(
        address=address,
        kind="agent",
        kind_fields={},
        environment=LayerValues({}),
        expanded_from=None,
        join="all",
        incoming=(),
        bindings=bindings,
        when=None,
        routes=(),
        attempts=2,
        on_reject=None,
        on_fail=None,
        outputs=outputs,
        programs={},
        children=(),
    )


def prepare(fixture, placement="file", *, describe=True, opened=None):
    value = b'{"note":"private body","result":"selected evidence"}'
    digest = hash_bytes(value)
    fixture.custody.blobs[digest] = value
    head = AcceptedHeadView("chosen", "report", digest, len(value), "application/json", "rev7", 7)
    contract = ResolvedOutputContract(
        stage="chosen",
        name="report",
        profile="contract_profile:typed-report@1",
        form="structured",
        schema=None,
        media_type="application/json",
        required=True,
        max_bytes=1024,
        checks=(),
        digest={},
        facts=(),
        requires=(),
        set_by={},
        content_type="ai-engineer:evidence_report@1",
    )
    binding = GraphBinding(
        "evidence",
        "from_any",
        ("other.report", "chosen.report"),
        "/result",
        True,
        ("inline", placement),
        needs=NeedDecl(("result",), "structured", ("source_count",), 1024, opened),
    )
    reader = stage("scan", (binding,))
    fixture.plan = seal_plan(
        reader,
        Admit("scan", 1, 2, "agent"),
        (Incoming("other", "open", False, (), ()), Incoming("chosen", "accepted", False, (), ())),
        {("chosen", "report"): head},
        {},
        check_input_presence=True,
        graph_stages={"scan": reader, "chosen": stage("chosen", outputs=(contract,))},
        source_attempts={"chosen": 3},
        describe_inputs=describe,
    )
    raw = encode_value(fixture.plan)
    digest = raw.pop("hash")
    assert digest == hash_canonical(raw)
    fixture.comp = compose_step_two(fixture.cfg, SealedPlanRow(raw, digest, "config", 2))


@pytest.mark.parametrize("placement", ["inline", "file", "both", "reference"])
def test_sealed_choice_reaches_only_its_receiver(placement):
    fixture = configured([], 2)
    prepare(fixture, placement)
    brief = fixture.comp.standing
    assert "stated.facets.topic" in brief and "stated.evidence" in brief
    assert "32768 bytes" in brief and "private-target" not in brief
    assert "declared facts source_count" in brief and "fields result" in brief
    assert ("open_reference" in brief) == (placement == "reference")

    async def inspect():
        spec = await fixture.adapter.materialize(fixture.cfg, fixture.comp, None, fixture.unit, 1)
        delivery = await fixture.adapter.deliver(spec, fixture.plan)
        assert delivery == await fixture.adapter.deliver(spec, fixture.plan)
        text, files = await opening(fixture.custody, spec.ref, delivery.document)
        assert "chosen.report" in brief and "attempt 3 revision rev7" in brief
        assert "ai-engineer:evidence_report@1" in brief and 'select "/result"' in brief
        assert "private body" not in text + brief and "other.report" not in text + brief
        if placement == "inline":
            assert text == 'Input evidence:\n"selected evidence"'
        assert ("selected evidence" in text) == (placement in {"inline", "both"})
        assert ("selected evidence" in str(files)) == (placement in {"file", "both"})
        with pytest.raises(ProviderRefused):
            await opening(fixture.custody, replace(spec.ref, session=2), delivery.document)
        document = json.loads(fixture.custody.blobs[delivery.document])
        assert document["items"][0]["source_hash"] != document["items"][0]["hash"]
        assert document["items"][0]["needs"]["fields"] == ["result"]

    asyncio.run(inspect())


@pytest.mark.parametrize(
    ("data", "limit"),
    [(("a" * 8191 + "界✓").encode(), 8192), ("€".encode(), 1), (b"\x00\xff\xaa", 2), (b"", 1)],
)
def test_reference_pages_round_trip_without_splitting_text_or_opening_past_eof(data, limit):
    recovered = b""
    while True:
        page = json.loads(reference_page(data, len(recovered), limit))
        assert page["hash"] == hash_bytes(data)
        if limit == 8192:
            assert page["encoding"] == "utf-8"
        block = (
            page["content"].encode()
            if page["encoding"] == "utf-8"
            else base64.b64decode(page["content"])
        )
        assert len(block) == page["returned"] <= limit
        recovered += block
        if page["next_offset"] is None:
            break
        assert block and len(recovered) == page["next_offset"]
    assert recovered == data
    with pytest.raises(ToolException):
        reference_page(data, max(1, len(data)), limit)


@pytest.mark.parametrize("empty_read", [False, True])
@pytest.mark.parametrize("extra_lookup", [False, True])
@pytest.mark.parametrize("placement", ["file", "both"])
def test_required_open_refuses_a_guess_then_allows_a_separate_read_and_submit(
    empty_read, extra_lookup, placement
):
    read = {"tool_calls": [{"name": "read_file", "args": {"file_path": "/inputs/evidence/report"}}]}
    first = (
        [
            {
                "tool_calls": [
                    {
                        "name": "read_file",
                        "args": {"file_path": "/inputs/evidence/report", "limit": 0},
                    }
                ]
            }
        ]
        if empty_read
        else []
    )
    wrong = (
        [{"tool_calls": [{"name": "read_file", "args": {"file_path": "/Q77"}}]}]
        if extra_lookup
        else []
    )
    fixture = case([*first, *wrong, submit("guessed"), read, *wrong, submit("selected evidence")])
    if extra_lookup:
        fixture.cfg = replace(fixture.cfg, input_guide="evidence@1")
    prepare(fixture, placement, opened=True)
    assert "open every delivered member" in fixture.comp.standing
    original = fixture.ctx.entries

    async def entries(kind, keys):
        if kind != "input_opened":
            return await original(kind, keys)
        return {
            op["key"]: SimpleNamespace(kind=kind, state="closed", facts=op["facts"])
            for op in fixture.rows.ops
            if op["op"] == "open" and op["kind"] == kind and (op["facts"]["call_id"],) in keys
        }

    fixture.ctx.entries = entries
    _, result = asyncio.run(drive(fixture))
    assert result.end == "complete"
    assert kinds(fixture).count("output_refused") == 1
    assert kinds(fixture).count("input_opened") == 1
    assert kinds(fixture).count("output_submitted") == 1


@pytest.mark.parametrize("placement", ["inline", "file", "reference"])
async def test_damaged_input_stops_delivery_before_read_or_submit(placement):
    fixture = case([])
    prepare(fixture, placement)
    spec = await fixture.adapter.materialize(fixture.cfg, fixture.comp, None, fixture.unit, 1)
    digest = fixture.plan.entries[0].sources[0].hash
    fixture.custody.blobs[digest] = b"substituted"
    with pytest.raises(ProviderRefused, match="INPUT_LOST"):
        await fixture.adapter.deliver(spec, fixture.plan)
    assert "input_opened" not in kinds(fixture)
    assert "output_submitted" not in kinds(fixture)


@pytest.mark.parametrize("placement", ["reference", "file"])
def test_prior_open_is_bound_to_its_delivery_and_session(placement):
    tool = "read_file" if placement == "file" else "open_reference"
    item = {
        "binding": "a",
        "path": "/a",
        "hash": "body",
        "placement": placement,
        "revision_id": "r5",
    }
    facts = dict(item, call_id="c1", plan_hash="plan", workspace_generation="gen")
    row = SimpleNamespace(state="closed", kind="input_opened", facts=facts)

    async def entries(kind, keys):
        assert kind == "input_opened" and keys == [("c1",)]
        return {"key": row}

    run = SimpleNamespace(
        ctx=SimpleNamespace(entries=entries),
        required_opens=(item,),
        workspace_generation="gen",
        spec=SimpleNamespace(composition_hash="plan"),
    )
    message = ToolMessage(content="ok", tool_call_id="c1", name=tool)
    assert asyncio.run(missing_open(run, [message])) is None
    assert tool in asyncio.run(missing_open(run, []))
    assert tool in asyncio.run(missing_open(run, [message.model_copy(update={"status": "error"})]))
    for field in facts:
        row.facts = {**facts, field: "other"}
        assert tool in asyncio.run(missing_open(run, [message]))


def test_opened_page_must_match_the_grant_and_actual_byte_count():
    body = "case π".encode()
    grant = {"size": len(body), "hash": hash_bytes(body)}
    result = reference_page(body, 0, 4)
    assert observed_page(result, grant) == {
        "size": len(body),
        "returned": 4,
        "offset": 0,
        "hash": hash_bytes(body[:4]),
    }
    for field, value in (
        ("hash", "other"),
        ("size", 9),
        ("offset", -1),
        ("returned", 2),
        ("content", ""),
        ("next_offset", None),
        ("next_offset", 2),
    ):
        assert observed_page(json.dumps({**json.loads(result), field: value}), grant) is None
    assert observed_page("not a response", grant) is None
    complete = json.loads(reference_page(body, 0, 8192))
    assert observed_page(json.dumps({**complete, "content": "changed"}), grant) is None
    assert first_gap([], 0) == 0
    assert first_gap([{"offset": 0, "returned": 0, "size": 0}], 0) is None
    assert first_gap([{"offset": 0, "returned": 8, "size": 7}], 7) == 0


def test_all_reference_pages_require_gap_free_observed_ranges():
    item = {
        "binding": "packet",
        "path": "handle",
        "placement": "reference",
        "revision_id": "r7",
        "hash": "source",
        "size": 10,
        "needs": {"opened": True, "all_pages": True},
    }
    rows = {}
    messages = []

    async def entries(kind, keys):
        return {k: rows[k] for k in keys}

    run = SimpleNamespace(
        ctx=SimpleNamespace(entries=entries),
        required_opens=(item,),
        workspace_generation="gen",
        spec=SimpleNamespace(composition_hash="plan"),
    )

    def add(offset, count, plan="plan"):
        key = str(len(rows))
        messages.append(ToolMessage(content="ok", tool_call_id=key, name="open_reference"))
        facts = {
            **item,
            "call_id": key,
            "workspace_generation": "gen",
            "plan_hash": plan,
            "page": {"offset": offset, "returned": count, "size": 10},
        }
        rows[(key,)] = SimpleNamespace(state="closed", kind="input_opened", facts=facts)

    add(6, 4)
    assert "offset=0" in asyncio.run(missing_open(run, messages))
    add(0, 3)
    add(0, 3)
    add(2, 2)
    add(4, 2, "another plan")
    assert "offset=4" in asyncio.run(missing_open(run, messages))
    add(4, 4)
    assert asyncio.run(missing_open(run, messages)) is None
    assert "offset=4" in asyncio.run(missing_open(run, messages[:-1]))


def test_a_wide_collection_does_not_hide_the_next_binding_or_break_the_byte_budget():
    fixture = case([])
    prepare(fixture)
    [entry] = fixture.plan.entries
    source = entry.sources[0]
    collection = replace(
        entry, form="collect", sources=tuple(replace(source, unit=f"case{i}") for i in range(100))
    )
    next_binding = replace(
        entry,
        binding="approval",
        needs=NeedDecl(opened=True, all_pages=True),
        sources=(replace(source, placement="reference", unit="register"),),
    )
    guide = "\n".join(_input_lines(replace(fixture.plan, entries=(collection, next_binding))))
    assert len(guide.encode()) <= SOURCE_GUIDE_BYTES
    assert "Use approval" in guide and "open every reference page" in guide
    assert "100 of 100" in guide and "register.report" in guide and "101 sources" in guide
    assert "case99.report" not in guide


def test_legacy_plan_keeps_its_instruction_and_hash():
    fixture = configured([], 1)
    prepare(fixture, describe=False)
    assert fixture.comp.standing == "The standing instruction."
    assert "context_version" not in encode_value(fixture.plan)
    assert "contract" not in encode_value(fixture.plan.entries[0].sources[0])


@pytest.mark.parametrize("placement", ["inline", "file", "reference"])
def test_new_input_guide_does_not_rewrite_sealed_prompts(placement):
    fixture = configured([], 2)
    prepare(fixture, placement)
    old = fixture.comp.standing
    assert "input_guide" not in encode_value(fixture.cfg)
    assert "failed extra lookup" not in old
    fixture.cfg = replace(fixture.cfg, input_guide="evidence@1")
    prepare(fixture, placement)
    assert "question IDs" in fixture.comp.standing
    assert "failed extra lookup" in fixture.comp.standing
    assert "species" in fixture.comp.standing
    assert "private body" not in fixture.comp.standing
    assert "JSON pointer" not in reference_tool().description
    assert "JSON pointer" in reference_tool(guided=True).description


def test_agent_repairs_unlinked_spans_before_recording():
    replies = [submit("report"), submit("report")]
    replies[0]["tool_calls"][0]["args"]["stated"] = {**V2, "evidence": []}
    replies[1]["tool_calls"][0]["args"]["stated"] = V2
    fixture = configured(replies, 2)
    prepare(fixture)
    _, result = asyncio.run(drive(fixture))
    assert result.end == "complete"
    assert kinds(fixture).count("output_refused") == 1
    assert kinds(fixture).count("output_submitted") == 1
    assert kinds(fixture).count("plan_delivered") == 1


@pytest.mark.parametrize("field", ["stated", "output", "value"])
def test_incomplete_submit_arguments_return_a_repairable_receipt(field):
    bad = submit("draft")
    del bad["tool_calls"][0]["args"][field]
    fixture = case([bad, submit("corrected")])
    _, result = asyncio.run(drive(fixture))
    assert result.end == "complete"
    assert kinds(fixture).count("output_refused") == 1
    assert kinds(fixture).count("output_submitted") == 1


@pytest.mark.parametrize("field", ["output", "stated"])
def test_prose_in_metadata_is_repairable_and_absent_from_receipt_fields(field):
    bad = submit("draft")
    prose = "private prose " * 2000
    bad["tool_calls"][0]["args"][field] = prose if field == "output" else {"comment": prose}
    fixture = case([bad, submit("corrected")])
    _, result = asyncio.run(drive(fixture))
    assert result.end == "complete"
    [rejection] = [
        op for op in fixture.rows.ops if op["op"] == "open" and op["kind"] == "output_refused"
    ]
    assert "private prose" not in str(rejection["facts"])
    assert rejection["facts"]["name"] == ("(undeclared)" if field == "output" else "summary")
    assert kinds(fixture).count("output_submitted") == 1


def test_parallel_writes_to_one_output_are_refused_as_a_group_then_repaired():
    batch = submit("one")
    batch["tool_calls"].extend(submit("two")["tool_calls"] + submit("three")["tool_calls"])
    fixture = case([batch, submit("one, two and three")])
    _, result = asyncio.run(drive(fixture))
    assert result.end == "complete"
    assert kinds(fixture).count("output_refused") == 3
    assert kinds(fixture).count("output_submitted") == 1


@pytest.mark.parametrize("parallel", [True, False])
def test_distinct_outputs_and_ordered_revisions_remain_independent(parallel):
    final = submit("final")
    final["tool_calls"].extend(submit("reference", "sources")["tool_calls"])
    fixture = case([final] if parallel else [submit("earlier"), final])
    summary = fixture.cfg.outputs[0]
    fixture.cfg = replace(fixture.cfg, outputs=(summary, replace(summary, name="sources")))
    fixture.ctx.outputs = EntrySubmitDesk(fixture.cfg, set())
    _, result = asyncio.run(drive(fixture))
    assert result.end == "complete"
    assert kinds(fixture).count("output_refused") == 0
    assert kinds(fixture).count("output_submitted") == (2 if parallel else 3)


def test_model_tool_advertises_the_selected_receipt_pair_and_facet_shape():
    fixture = configured([], 2)
    source = fixture.cfg.outputs[0]
    assert "private-target" not in submit_tool(fixture.cfg).description
    receipt = replace(source, name="proof", form="receipt", candidate_registration=None)
    tool = submit_tool(replace(fixture.cfg, outputs=(source, receipt)))
    props = tool.args_schema["properties"]
    assert props["value"]["anyOf"][1]["properties"]["source"]["enum"] == ["summary"]
    assert props["value"]["anyOf"][1]["properties"]["target"]["enum"] == ["effect:private-target@1"]
    assert set(props["stated"]["properties"]["facets"]["properties"]) == {"topic"}
    assert '"source":"summary"' in tool.description


@pytest.mark.parametrize(
    ("version", "stated", "body", "outcome"),
    [
        (1, V1, b"report", "recorded"),
        (1, V1 | {"evidence": []}, b"report", "refused"),
        (1, V2, b"report", "refused"),
        (2, V2, b"report", "recorded"),
        (2, V2 | {"assertions": ["A1", "A2"]}, b"report", "refused"),
        (2, V2 | {"assertions": ["A1"] * 129}, b"report", "refused"),
        (2, V2 | {"facets": {"topic": "sdk", "extra": "spoof"}}, b"report", "refused"),
        (2, V2 | {"evidence": [{"assertion": "A2", "span": "S1"}]}, b"report", "refused"),
        (2, V2 | {"evidence": [{"assertion": "A1", "span": "bad id"}]}, b"report", "refused"),
        pytest.param(2, V2, b"x" * 32769, "refused", id="oversize"),
        (2, V2, b"\xff", "refused"),
    ],
)
def test_candidate_boundary(version, stated, body, outcome):
    desk = configured([], version).ctx.outputs
    answer = asyncio.run(desk.submit("id", "summary", hash_bytes(body), len(body), stated, body))
    assert answer.outcome == outcome
    assert bool(desk.owed()) == (outcome == "refused")


@pytest.mark.parametrize("passed", [True, False])
@pytest.mark.asyncio
async def test_committed_candidate_receipt_is_scoped_and_bounded(passed, monkeypatch):
    fixture = configured([], 1)
    source = fixture.cfg.outputs[0]
    receipt = replace(source, name="proof", form="receipt", candidate_registration=None)
    fixture.cfg = replace(fixture.cfg, outputs=(source, receipt))
    prepare(fixture)
    target = "effect:private-target@1"
    assert '"target":"effect:private-target@1"' in fixture.comp.standing
    assert "source hash sha256:" in fixture.comp.standing
    calls = []
    delays = []

    async def wait(delay):
        delays.append(delay)

    async def read(*args):
        calls.append(args)
        if len(calls) == 1 or args[1] != 2:
            return None
        return {
            "served_revision": "rev-2",
            "registration_state": "restricted_candidate",
            "postconditions": [
                {
                    "name": "uses_cite_assertions",
                    "ok": passed,
                    "missing": [] if passed else ["secret"],
                }
            ],
        }

    monkeypatch.setattr(asyncio, "sleep", wait)
    desk = EntrySubmitDesk(fixture.cfg, set(), receipt_reader=read)
    assert await desk.resolve_receipt("summary", 2, target) is None
    desk.submitted.add("summary")
    assert await desk.resolve_receipt("summary", 2, target + "0") is None
    assert await desk.resolve_receipt("proof", 2, target) is None
    assert calls == []
    observed = await desk.resolve_receipt("summary", 2, target)
    assert observed == {
        "served_revision": "rev-2",
        "registration_state": "restricted_candidate",
        "checks_passed": passed,
    }
    assert calls == [("summary", 2, target)] * 2
    delays.clear()
    assert await desk.resolve_receipt("summary", 1, target) is None
    assert 0 < sum(delays) <= 5
    assert calls[2:] == [("summary", 1, target)] * 6
