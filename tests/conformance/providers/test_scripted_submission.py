"""Exercise the released Deep Agents graph against the real session recorder and submit desk."""

import asyncio
import logging
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from jsonschema import Draft202012Validator
from langgraph.checkpoint.memory import InMemorySaver
from tests.conformance.agent_configuration import catalog_item, worker_config

from mission_control.adapters.providers.conformance.session import (
    verify_pins,
    verify_scripted_submission,
)
from mission_control.adapters.providers.deep_agents import model_factory as model_factory_module
from mission_control.adapters.providers.deep_agents.adapter import DeepAgentsAdapter
from mission_control.adapters.providers.deep_agents.checkpoint_store import SelectionScope
from mission_control.adapters.providers.deep_agents.kernel.submit import submit_tool
from mission_control.adapters.providers.deep_agents.model_factory import ModelSettings
from mission_control.application.engine.session_collaborators import (
    EntrySubmitDesk,
    FixedWindowKeeper,
    UnmeteredBudget,
)
from mission_control.application.ports.provider_port import BoundaryState, Composition
from mission_control.application.ports.session_recorder_port import ClaimedBatch
from mission_control.application.record.session_recorder import SessionRecorder
from mission_control.domain.agents.agent_configuration import ConfigOutput, standing_text
from mission_control.domain.engine.canonical_json import (
    decode_value,
    encode_value,
    hash_bytes,
    write_canonical,
)
from mission_control.domain.engine.sealed_plan import SealedPlan
from mission_control.domain.engine.unit_wire import UnitRef
from mission_control.domain.record.entry_types import AppendResult
from mission_control.domain.record.redaction import RedactionPatterns


class Saver(InMemorySaver):
    def __init__(self):
        super().__init__()
        self.selection = SelectionScope(self.selection_head, self.adopt_selection)

    async def selection_head(self, thread, namespace, marker):
        for point, (_, metadata, _) in sorted(
            self.storage[thread][namespace].items(), reverse=True
        ):
            details = self.serde.loads_typed(metadata)
            if marker in (details.get("mc_resume_selection"), details.get("mc_adopted_selection")):
                return point
        return None

    async def adopt_selection(self, thread, namespace, head, marker):
        body, metadata, parent = self.storage[thread][namespace][head]
        details = {**self.serde.loads_typed(metadata), "mc_adopted_selection": marker}
        self.storage[thread][namespace][head] = body, self.serde.dumps_typed(details), parent

    async def aget_tuple(self, config):
        cfg = config["configurable"]
        if (point := await self.selection.point(cfg)) is not None:
            config = {**config, "configurable": {**cfg, "checkpoint_id": point}}
        return await super().aget_tuple(config)

    async def claim(self, driver, *, thread_id=None):
        self.driver = driver


class Store:
    def __init__(self):
        self.saver = Saver()

    def for_session(self, *args):
        return self.saver


class Custody:
    def __init__(self):
        self.blobs = {}

    async def put(self, tenant, data, media_type, **kwargs):
        digest = hash_bytes(data)
        self.blobs[digest] = data
        return digest

    async def get(self, tenant, digest):
        return self.blobs[digest]


class Rows:
    def __init__(self):
        self.ops = []

    async def append_entries(self, scope, run, address, attempt, session, sub, batch, ops):
        self.ops.extend(ops)
        return AppendResult(batch.id if isinstance(batch, ClaimedBatch) else batch, (), (), 0)

    async def entries_by_key(self, *args):
        return []


class Mailbox:
    async def at_boundary(self, boundary, known):
        return BoundaryState("active", ())


def case(
    replies, *, form="text", schema=None, facts=(), plan=None, body=None, model_name="scripted"
):
    unit = UnitRef(uuid4(), "test", uuid4(), "scan", 1)
    media = {
        "text": "text/plain",
        "structured": "application/json",
        "file": "application/octet-stream",
    }[form]
    output = ConfigOutput("summary", form, media, True, False, schema, facts)
    cfg = worker_config(
        "provider:deep_agents",
        catalog_item(
            "model:default@1",
            body
            or {
                "kind": "scripted",
                "model_name": model_name,
                "scripts": {"scan": {"replies": replies, "when_exhausted": "stop"}},
            },
        ),
        "The standing instruction.",
        (output,),
    )
    custody, rows, store = Custody(), Rows(), Store()
    sink = SessionRecorder(
        rows, custody, RedactionPatterns("", ()), lambda: datetime.now(UTC), logging.getLogger()
    ).sink(unit, 1, provider="provider:deep_agents")
    ctx = SimpleNamespace(
        repair=(),
        repair_number=0,
        release=None,
        driver=(1, 1),
        segment_s=60,
        record=sink,
        entries=sink.entries,
        mailbox=Mailbox(),
        keeper=FixedWindowKeeper(),
        budget=UnmeteredBudget(),
        outputs=EntrySubmitDesk(cfg, set()),
        beat=lambda point: None,
        cancelled=lambda: False,
    )
    digest = hash_bytes(b"plan")
    return SimpleNamespace(
        unit=unit,
        cfg=cfg,
        custody=custody,
        rows=rows,
        ctx=ctx,
        store=store,
        adapter=DeepAgentsAdapter(custody, store, False),
        comp=Composition(standing_text(cfg), (), None, 20000, digest),
        plan=plan or SealedPlan("scan", 1, (), digest),
    )


async def drive(case):
    spec = await case.adapter.materialize(case.cfg, case.comp, None, case.unit, 1)
    delivery = await case.adapter.deliver(spec, case.plan)
    case.ctx.delivery = delivery.document
    return spec, await case.adapter.drive(spec.ref, spec, case.ctx)


def submit(value="one SDK", output="summary"):
    return {
        "tool_calls": [
            {"name": "submit_output", "args": {"output": output, "value": value, "stated": {}}}
        ]
    }


def kinds(case):
    return [op["kind"] for op in case.rows.ops if op["op"] == "open"]


@pytest.mark.parametrize(
    ("array_rows", "value", "recorded"),
    [
        (False, ["left"], True),
        (False, [["left"]], False),
        (True, [["left"], [], ["right"]], True),
        (True, ["left"], False),
    ],
)
def test_collection_array_schema_at_tool_and_submit_desk(array_rows, value, recorded):
    schema = catalog_item("schema:row@1", {"type": "array", "items": {"type": "string"}})
    output = ConfigOutput(
        "rows",
        "collection",
        "application/json",
        True,
        False,
        schema,
        (),
        array_valued_rows=array_rows,
    )
    sealed = encode_value(output)
    assert ("array_valued_rows" in sealed) == array_rows
    cfg = worker_config(
        "provider:deep_agents",
        catalog_item("model:default@1", {}),
        "Read rows.",
        (decode_value(ConfigOutput, sealed),),
    )
    arguments = {"output": "rows", "value": value, "stated": {}}
    assert Draft202012Validator(submit_tool(cfg).args_schema).is_valid(arguments) == recorded
    body = write_canonical(value)
    reply = asyncio.run(
        EntrySubmitDesk(cfg, set()).submit("once", "rows", hash_bytes(body), len(body), {}, body)
    )
    assert (reply.outcome == "recorded") == recorded
    if not recorded:
        assert reply.refusals[0].where == "/value/0"


def test_scripted_submission():
    verify_pins(
        Path(__file__).resolve().parents[3] / "src/mission_control/adapters/providers/deep_agents"
    )
    c = case([submit()], model_name="claude-sonnet-4-6")
    asyncio.run(verify_scripted_submission(c.adapter, c.cfg, c.comp, c.unit, c.plan, c.ctx))
    assert {"model_call", "message", "tool_call", "output_submitted", "point"} <= set(kinds(c))
    assert c.custody.blobs[hash_bytes(b"one SDK")] == b"one SDK"


@pytest.mark.parametrize(("fault", "end"), [("refusal", "declined"), ("cut_short", "cut_short")])
def test_end_of_drive(fault, end):
    c = case([{"text": "model reply", "fault": fault}])
    _, result = asyncio.run(drive(c))
    assert (result.kind, result.end) == ("ended", end)
    assert kinds(c).count("fault") == 1
    assert "output_submitted" not in kinds(c)


def test_invalid_output_then_recorded():
    c = case(
        [submit({}, "missing"), submit({"count": "bad"}), submit({"count": 2})],
        form="structured",
        schema=catalog_item(
            "schema:test@1",
            {"type": "object", "properties": {"count": {"type": "integer"}}, "required": ["count"]},
        ),
    )
    _, result = asyncio.run(drive(c))
    assert result.end == "complete"
    assert kinds(c).count("output_refused") == 2
    assert kinds(c).count("output_submitted") == 1
    assert hash_bytes(b'{"count":2}') in c.custody.blobs


def test_file_output():
    c = case(
        [
            {
                "tool_calls": [
                    {
                        "name": "write_file",
                        "args": {"file_path": "/report.txt", "content": "report"},
                    }
                ]
            },
            submit("/report.txt"),
        ],
        form="file",
    )

    async def exercise():
        spec, result = await drive(c)
        assert result.end == "complete"
        files = await c.adapter.collect(spec.ref)
        assert [(file.path, file.hash) for file in files] == [
            ("/report.txt", hash_bytes(b"report"))
        ]

    asyncio.run(exercise())


def test_usage_and_retry():
    c = case(
        [
            {
                "text": "retry",
                "fault": "rate_limit",
                "usage": {"input_tokens": 31, "output_tokens": 9},
            }
        ]
    )
    _, result = asyncio.run(drive(c))
    assert result.end == "complete" and kinds(c).count("provider_status") == 1
    (closed,) = [op for op in c.rows.ops if op["kind"] == "model_call" and op["op"] == "close"]
    assert closed["facts"]["input_tokens"] == 31 and closed["facts"]["output_tokens"] == 9


@pytest.mark.parametrize(
    ("form", "bad"), [("file", "/missing"), ("file", 42), ("text", 42), ("text", "")]
)
def test_bad_submission_form_records_refusal(form, bad):
    c = case([submit(bad)], form=form)
    asyncio.run(drive(c))
    assert kinds(c).count("output_refused") == 1 and "output_submitted" not in kinds(c)


def test_binary_file_submission():
    from mission_control.domain.engine.sealed_plan import PlanEntry, PlanSource

    raw = b"\x00\xff\x80"
    digest = hash_bytes(raw)
    src = PlanSource(
        "inputs.payload",
        None,
        None,
        "payload",
        digest,
        len(raw),
        "application/octet-stream",
        "file",
    )
    entry = PlanEntry("data", "from", None, (src,))
    c = case(
        [submit("/inputs/data/payload")],
        form="file",
        plan=SealedPlan("scan", 1, (entry,), hash_bytes(b"plan")),
    )
    c.custody.blobs[digest] = raw
    asyncio.run(drive(c))
    writes = [op for op in c.rows.ops if op["kind"] == "output_submitted" and op["op"] == "open"]
    assert (
        len(writes) == 1 and writes[0]["body"]["hash"] == digest and writes[0]["body"]["size"] == 3
    )


@pytest.mark.parametrize(("status", "kind"), [(429, "rate_limited"), (503, "provider_error")])
def test_actual_sdk_transients_are_retried(monkeypatch, status, kind):
    import httpx
    from openai import InternalServerError, RateLimitError

    from mission_control.adapters.providers.deep_agents.scripted_model import ScriptedChatModel

    real_chunks = ScriptedChatModel._chunks
    tries = []

    def chunks(self, messages):
        if not tries:
            tries.append(1)
            response = httpx.Response(
                status, request=httpx.Request("POST", "https://vendor.invalid")
            )
            error = RateLimitError if status == 429 else InternalServerError
            raise error("simulated response", response=response, body={})
        yield from real_chunks(self, messages)

    monkeypatch.setattr(ScriptedChatModel, "_chunks", chunks)
    c = case([submit()])
    asyncio.run(drive(c))
    statuses = [
        op["facts"]["status"]
        for op in c.rows.ops
        if op["kind"] == "provider_status" and op["op"] == "open"
    ]
    assert statuses == [kind] and "output_submitted" in kinds(c)


def test_vendor_environment_is_closed(monkeypatch):
    from mission_control.adapters.providers.deep_agents.model_factory import model_factory

    for key in (
        "OPENAI_ORG_ID",
        "OPENAI_ORGANIZATION",
        "OPENAI_PROJECT_ID",
        "OPENAI_PROXY",
        "OPENAI_BASE_URL",
        "OPENAI_API_BASE",
        "LANGSMITH_GATEWAY",
        "LANGSMITH_GATEWAY_API_KEY",
    ):
        monkeypatch.setenv(key, "https://unselected.invalid")
    monkeypatch.setattr(model_factory_module, "SETTINGS", ModelSettings())
    monkeypatch.setenv("OPENAI_CUSTOM_HEADERS", "X-Unrequested: do-not-send")
    model = model_factory(
        {"kind": "vendor", "vendor": "openai", "model": "test", "key": "model_key"},
        "scan",
        False,
        keys={"model_key": "unit-test-key"},
    )
    try:
        for client in (model.root_client, model.root_async_client):
            assert str(client.base_url) == "https://api.openai.com/v1/"
            assert client.organization is None and client.project is None
            assert "X-Unrequested" not in client.default_headers
            assert client._client.trust_env is False
        assert not model.openai_proxy and model.openai_organization is None
        assert not model._langsmith_gateway_headers
        assert model._get_request_payload([])["model"] == "test"
    finally:
        model.root_client.close()
        asyncio.run(model.root_async_client.close())


def test_window_state_channel_and_fork_driver(monkeypatch):
    from mission_control.adapters.postgres.wrappers import functions
    from mission_control.adapters.providers.deep_agents.checkpoint_store import (
        CheckpointStore,
        config_for,
    )
    from mission_control.adapters.providers.deep_agents.classify import saved_messages

    async def exercise():
        c = case([submit()])
        spec, _ = await drive(c)
        assert "_mc_window" in spec.native.channels
        cfg = config_for(spec.ref.handle["thread_id"])
        messages = await saved_messages(c.store.saver, cfg)
        assert [m.type for m in messages] == ["human", "ai", "tool"]
        store = CheckpointStore(None, c.custody)
        saver = store.for_session(
            functions.Scope(c.unit.tenant, c.unit.application), c.unit.run_id, c.unit.address, 1, 1
        )
        claims = []

        async def record_claim(pool, scope, thread, drive, attempt):
            claims.append((thread, drive, attempt))

        monkeypatch.setattr(functions, "claim_provider_session", record_claim)

        async def process(thread, driver):
            await saver.claim(driver, thread_id=thread)
            await asyncio.sleep(0)
            assert saver._driver({"thread_id": thread}) == driver
            with pytest.raises(ValueError, match="outside its claimed thread"):
                saver._driver({"thread_id": "elsewhere"})

        await asyncio.gather(process("source", (1, 1)), process("fork", (2, 3)))
        assert claims == [("source", 1, 1), ("fork", 2, 3)]

    asyncio.run(exercise())
