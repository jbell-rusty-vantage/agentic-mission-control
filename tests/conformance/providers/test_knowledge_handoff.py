"""Follow a restricted report through lookup, dispatch, recovery and the admission gate."""

import json
from uuid import uuid4

import httpx
import pytest
from joserfc import jwt

from mission_control.adapters.knowledge.candidate_dispatcher import CandidateDispatcher
from mission_control.adapters.local.export_publication import knowledge_delivery
from mission_control.adapters.local.local_issuer_keys import generate_issuer_key
from mission_control.domain.engine.canonical_json import hash_bytes, hash_canonical


class Custody:
    body = b"One observation. [A1]"

    async def get(self, tenant, digest):
        return self.body


@pytest.fixture
def candidate(tmp_path):
    key = tmp_path / "issuer"
    key.write_text(json.dumps(generate_issuer_key()), encoding="utf-8")
    target = "effect:private@1"
    content_type = "ai-engineer:evidence_report@2"
    route = {
        "target": target,
        "content_types": [content_type],
        "max_bytes": 32768,
        "mc_application": "edu",
        "mc_tenant": str(uuid4()),
        "ks_application": "ai-engineer",
        "ks_tenant": str(uuid4()),
        "ks_installation": "proof",
        "issuer": "proof",
        "issuer_key_file": str(key),
        "subject": "work",
        "binding": "aiengineer-postgres",
        "audience": "knowledge",
        "url": "http://127.0.0.1:8901",
        "native_contract": {"name": "evidence-report-candidate", "version": "v1"},
        "pinned_schema": None,
    }
    config = tmp_path / "route"
    config.write_text(json.dumps(route), encoding="utf-8")
    revision = str(uuid4())
    row = {
        "revision": revision,
        "registrationKey": f"{revision}/{target}",
        "run": str(uuid4()),
        "address": "draft",
        "attempt": 1,
        "size": len(Custody.body),
        "hash": hash_bytes(Custody.body),
        "intent": {"target": target, "audience": "named_judges", "content_type": content_type},
        "stated": {
            "assertions": ["A1"],
            "facets": {"topic": "tasks"},
            "evidence": [{"assertion": "A1", "span": "S1"}],
        },
    }
    return CandidateDispatcher(config, None, Custody()), row


def applied(request, row):
    envelope = json.loads(request.content)
    payload = envelope["input"]["inlinePayload"]
    assert payload["body"].encode() == Custody.body
    assert payload["evidence"] == row["stated"]["evidence"]
    assert envelope["operation"] == "report.register"
    receipt = {
        "handle": {
            **{
                key: envelope[key]
                for key in ("protocolVersion", "tenant", "application", "binding")
            },
            "operationId": str(uuid4()),
        },
        "effect": envelope["effect"],
        "outcome": "applied",
        "nativeReceiptRef": {
            "kind": "artifact",
            "version": "evidence-report-candidate.v1",
            "id": "candidate-" + row["revision"],
            "digest": row["hash"],
            "tenant": envelope["tenant"],
            "binding": envelope["binding"],
        },
        "details": {
            "state": "restricted_candidate",
            "changeDigest": hash_canonical(payload),
            "servedRevision": row["revision"],
            "topic": payload["facets"]["topic"],
            "evidence": payload["evidence"],
            "contentType": payload["contentType"],
            "postconditions": [{"name": "uses_cite_assertions", "ok": True, "missing": []}],
        },
    }
    return {**receipt, "digest": hash_canonical(receipt)}


async def test_lost_reply_recovers_the_original_effect(candidate):
    worker, row = candidate
    calls, receipts = [], []

    def exchange(request):
        token = request.headers["Authorization"].removeprefix("Bearer ")
        claims = jwt.decode(token, worker.operations.key, algorithms=["EdDSA"]).claims
        assert claims["effect"]["effectKey"] == row["registrationKey"]
        calls.append(claims["operations"])
        if request.method == "GET":
            if receipts:
                return httpx.Response(200, json={"disposition": "found", "receipt": receipts[0]})
            return httpx.Response(200, json={"disposition": "not_found"})
        receipts.append(applied(request, row))
        raise httpx.ReadTimeout("reply lost")

    async with httpx.AsyncClient(transport=httpx.MockTransport(exchange)) as client:
        with pytest.raises(httpx.ReadTimeout):
            await worker.dispatch(client, row)
        assert await worker.dispatch(client, row) == ("registered", receipts[0])
    assert calls == [["receipt.get"], ["report.register"], ["receipt.get"]]


@pytest.mark.parametrize(
    ("section", "key"),
    [
        ("handle", "tenant"),
        ("handle", "application"),
        ("effect", "originatingOrigin"),
        ("effect", "semanticPayloadDigest"),
        ("nativeReceiptRef", "id"),
        ("nativeReceiptRef", "digest"),
        ("nativeReceiptRef", "binding"),
        ("details", "servedRevision"),
        ("details", "changeDigest"),
        ("details", "contentType"),
        ("details", "evidence"),
        ("details", "topic"),
        ("details", "state"),
    ],
)
async def test_unrelated_self_consistent_receipt_is_never_registered(candidate, section, key):
    worker, row = candidate

    def exchange(request):
        if request.method == "GET":
            return httpx.Response(200, json={"disposition": "not_found"})
        receipt = applied(request, row)
        receipt[section][key] = "unrelated"
        del receipt["digest"]
        return httpx.Response(200, json={**receipt, "digest": hash_canonical(receipt)})

    async with httpx.AsyncClient(transport=httpx.MockTransport(exchange)) as client:
        assert await worker.dispatch(client, row) == ("reconciling", {"code": "RECEIPT_MISMATCH"})


@pytest.mark.parametrize("defect", ["target", "registrationKey", "size", "hash", "evidence"])
async def test_invalid_transfer_never_leaves_custody(candidate, defect):
    worker, row = candidate
    if defect == "target":
        row["intent"]["target"] = "other"
    elif defect == "evidence":
        row["stated"]["evidence"] = []
    else:
        row[defect] = 1 if defect == "size" else "other"
    transport = httpx.MockTransport(lambda _: pytest.fail("Invalid candidate left custody"))
    async with httpx.AsyncClient(transport=transport) as client:
        assert (await worker.dispatch(client, row))[0] == "refused"


@pytest.mark.parametrize(
    "checks",
    [
        None,
        [],
        [None],
        [{"name": "other", "ok": True, "missing": []}],
        [{"name": "uses_cite_assertions", "ok": False, "missing": ["A1"]}],
        [{"name": "uses_cite_assertions", "ok": True, "missing": ["A1"]}],
    ],
)
async def test_failed_checks_allow_review_but_block_publication(candidate, checks):
    worker, row = candidate

    def exchange(request):
        if request.method == "GET":
            return httpx.Response(200, json={"disposition": "not_found"})
        receipt = applied(request, row)
        receipt["details"]["postconditions"] = checks
        del receipt["digest"]
        return httpx.Response(200, json={**receipt, "digest": hash_canonical(receipt)})

    async with httpx.AsyncClient(transport=httpx.MockTransport(exchange)) as client:
        state, receipt = await worker.dispatch(client, row)
        assert state == "registered"
        delivery = {
            "candidate_receipt": receipt,
            "candidate_key": row["registrationKey"],
            "candidate_revision_id": row["revision"],
            "hash": row["hash"],
        }
        assert await knowledge_delivery(client, worker.operations, delivery, b"") == (
            "refused",
            {"reason": "candidate_postcondition", "revision": row["revision"]},
        )


@pytest.mark.parametrize("field", ["binding", "ks_application", "native_contract"])
async def test_foreign_profile_refused_before_contact(candidate, field):
    worker, row = candidate
    worker.route[field] = "other"
    transport = httpx.MockTransport(lambda _: pytest.fail("Misdirected candidate left custody"))
    async with httpx.AsyncClient(transport=transport) as client:
        assert (await worker.dispatch(client, row))[0] == "refused"


@pytest.mark.parametrize(
    "field",
    [
        "subject",
        "installationId",
        "issuer",
        "tenantId",
        "applicationId",
        "runId",
        "operationId",
        "operationAttempt",
    ],
)
async def test_rehashed_wrong_origin_cannot_settle(candidate, field):
    worker, row = candidate

    def exchange(request):
        if request.method == "GET":
            return httpx.Response(200, json={"disposition": "not_found"})
        receipt = applied(request, row)
        origin = receipt["effect"]["originatingOrigin"]
        if field in origin:
            origin[field] = "neighbor"
        else:
            origin["mission"][field] = 2 if field == "operationAttempt" else "neighbor"
        del receipt["digest"]
        return httpx.Response(200, json={**receipt, "digest": hash_canonical(receipt)})

    async with httpx.AsyncClient(transport=httpx.MockTransport(exchange)) as client:
        assert await worker.dispatch(client, row) == ("reconciling", {"code": "RECEIPT_MISMATCH"})


@pytest.mark.parametrize(
    ("code", "reason", "status", "state", "mapped"),
    [
        ("EFFECT_CONFLICT", None, 409, "refused", True),
        ("CONFLICT", "idempotency", 409, "refused", True),
        ("IDEMPOTENCY_CONFLICT", None, 409, "refused", True),
        ("CONFLICT", "head", 409, "reconciling", False),
        ("EFFECT_CONFLICT", None, 503, "reconciling", False),
        # KS sends 429. The synthetic 422 checks classification by supplier code.
        ("BUDGET_EXHAUSTED", None, 429, "refused", False),
        ("BUDGET_EXHAUSTED", None, 422, "refused", False),
        ("STALE_DECISION", None, 409, "refused", False),
        ("UNRESOLVED_EFFECT", None, 409, "reconciling", False),
    ],
)
async def test_invocation_failure_preserves_supplier_identity(
    candidate, code, reason, status, state, mapped
):
    worker, row = candidate

    def exchange(request):
        if request.method == "GET":
            return httpx.Response(200, json={"disposition": "not_found"})
        return httpx.Response(status, json={"code": code, "reason": reason, "extra": "private"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(exchange)) as client:
        result, detail = await worker.dispatch(client, row)
        assert result == state
        assert detail == {
            "code": code,
            "status": status,
            **({"mc_code": "CONTENT_CONFLICT"} if mapped else {}),
        }


@pytest.fixture
def workflow_call(candidate):
    from mission_control.adapters.knowledge.operations import KnowledgeOperations
    from mission_control.application.run.knowledge_port import (
        KnowledgeCall,
        KnowledgeOrigin,
    )

    dispatcher, row = candidate
    route = {
        **dispatcher.route,
        "routes": ["free_only"],
        "purpose": "research",
        "project": "proj",
        "principal": "agent",
        "catalog_hash": hash_canonical(1),
        "profile_hash": hash_canonical(2),
    }
    port = KnowledgeOperations(route)
    origin = KnowledgeOrigin(
        route["mc_tenant"],
        route["mc_application"],
        row["run"],
        "map/scope[1]/review",
        2,
        hash_canonical("unit"),
        "research",
        "free_only",
    )
    call = KnowledgeCall(origin, "prepare", "inventory", "stable", {"inputs": []})

    return port, call


@pytest.mark.parametrize(
    ("status", "code", "retryable"),
    [(429, "BUDGET_EXHAUSTED", True), (409, "STALE_DECISION", False)],
)
async def test_workflow_failure_separates_retry_from_candidate_refusal(
    workflow_call, monkeypatch, status, code, retryable
):
    from mission_control.application.run.knowledge_port import KnowledgeFailure

    port, call = workflow_call

    def exchange(request):
        assert request.url.path.endswith("/workflow")
        return httpx.Response(status, json={"code": code})

    client = httpx.AsyncClient(transport=httpx.MockTransport(exchange))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: client)
    with pytest.raises(KnowledgeFailure) as failure:
        await port.request(call)
    assert failure.value.code == code
    assert failure.value.retryable is retryable


def test_workflow_nonce_and_scope(workflow_call):
    from dataclasses import replace

    from mission_control.application.run.knowledge_port import KnowledgeFailure

    port, call = workflow_call
    origin = call.origin

    def claims():
        return jwt.decode(port.workflow_credential(call), port.key, algorithms=["EdDSA"]).claims

    first, second = claims(), claims()
    assert first["jti"] != second["jti"] and first["dispatchId"] != second["dispatchId"]
    assert first["logicalKey"] == second["logicalKey"] == "stable"
    assert first["requestHash"] == hash_canonical(call.payload)
    assert first["origin"]["mission"]["operationAttempt"] == 2
    assert first["address"] == origin.address
    for changed in (
        {"tenant": "other"},
        {"application": "other"},
        {"purpose": "other"},
        {"route": "paid"},
    ):
        with pytest.raises(KnowledgeFailure, match="SCOPE_DENIED"):
            port.workflow_credential(replace(call, origin=replace(origin, **changed)))


def test_pending_wake_is_signed_correlated_and_consumed_once():
    from joserfc.jwk import OKPKey

    from mission_control.adapters.knowledge.operations import WakeVerifier
    from mission_control.adapters.local.local_issuer_keys import public_key_set
    from mission_control.adapters.temporal.runtime.workflows.compute_unit import ComputeUnitWorkflow
    from mission_control.application.run.knowledge_port import KnowledgeFailure

    private = generate_issuer_key()
    scope = {
        name: str(uuid4())
        for name in [
            "issuer",
            "audience",
            "tenant",
            "binding",
            "application",
            "project",
            "installation",
        ]
    }
    verifier = WakeVerifier({**scope, "public": public_key_set(private)["keys"][0]})
    run = uuid4()
    operation = str(uuid4())
    request = hash_bytes(b"reserved")
    body = {
        **scope,
        "schema": "ks.wake.v1",
        "issued": 100,
        "run": str(run),
        "address": "known",
        "attempt": 2,
        "request": request,
        "operation": operation,
        "event": hash_canonical(["finish", operation]),
    }

    def sign(**delta):
        return jwt.encode(
            {"typ": "ks-wake+jwt", "alg": "EdDSA", "kid": private["kid"]},
            {**body, **delta},
            OKPKey.import_key(private),
            algorithms=["EdDSA"],
        ).encode()

    token = sign()
    *_, correlation = verifier.verify(token, 120)
    assert verifier.verify(token, 120) == (run, "known", 2, hash_canonical([request, operation]))
    for bad in [sign(**{k: "wrong"}) for k in [*scope, "event", "schema", "operation"]] + [
        sign(issued=1),
        token[:-7] + b"invalid",
    ]:
        with pytest.raises(KnowledgeFailure, match="WAKE_DENIED"):
            verifier.verify(bad, 130)
    workflow = ComputeUnitWorkflow()
    workflow.knowledge_wake(correlation, 2)
    assert not workflow.awake
    workflow.waiting = (correlation, 2)
    workflow.knowledge_wake("different", 2)
    workflow.knowledge_wake(correlation, 1)
    assert not workflow.awake
    workflow.knowledge_wake(correlation, 2)
    assert workflow.awake
    workflow.awake = False
    workflow.knowledge_wake(correlation, 2)
    assert not workflow.awake
