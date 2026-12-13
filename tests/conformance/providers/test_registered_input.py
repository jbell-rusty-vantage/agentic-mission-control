"""Exercise the receipt guard on the exact plan handed to a Deep Agents reader."""

import asyncio
import json
from dataclasses import replace

import pytest
from tests.conformance.providers.test_stage_context import configured, stage

from mission_control.adapters.providers.deep_agents.delivery import opening
from mission_control.application.ports.provider_port import ProviderRefused
from mission_control.domain.agents.candidate_contract import RegistrationRoute
from mission_control.domain.context.composition_stand_in import compose_step_two
from mission_control.domain.engine.canonical_json import encode_value, hash_bytes
from mission_control.domain.engine.compiler.compile_types import (
    GraphBinding,
    ResolvedOutputContract,
)
from mission_control.domain.engine.compiler.manifest_types import NeedDecl
from mission_control.domain.engine.scheduler.activation import Incoming
from mission_control.domain.engine.scheduler.decisions import Admit
from mission_control.domain.engine.scheduler.state import AcceptedHeadView
from mission_control.domain.engine.sealed_plan import seal_plan
from mission_control.domain.engine.unit_wire import SealedPlanRow


def report_pair(changes):
    fixture = configured([], 1)
    fixture.adapter.registration = RegistrationRoute(
        str(fixture.unit.tenant),
        fixture.unit.application,
        "preview",
        "ai-engineer",
        "aiengineer-postgres",
        "effect:candidate@1",
        ("ai-engineer:evidence_report@1",),
    )
    data = b"restricted finding"
    sha = hash_bytes(data)
    proof = {
        "operation": {
            "protocolVersion": "ks.knowledge_operation.v2",
            "application": "ai-engineer",
            "tenant": "preview",
            "binding": "aiengineer-postgres",
        },
        "key": "rev3/effect:candidate@1",
        "target": "effect:candidate@1",
        "served_revision": "rev3",
        "disposition": "applied",
        "registration_state": "restricted_candidate",
        "checks_passed": True,
        "evidence_ref": hash_bytes(b"native"),
        "artifact": {
            "digest": sha,
            "kind": "artifact",
            "version": "evidence-report-candidate.v1",
            "id": "candidate-rev3",
            "tenant": "preview",
            "binding": "aiengineer-postgres",
        },
    }
    for key, value in changes.items():
        if "." in key:
            group, field = key.split(".")
            proof[group][field] = value
        else:
            proof[key] = value
    raw = json.dumps(proof).encode()
    fixture.custody.blobs.update({sha: data, hash_bytes(raw): raw})
    report = ResolvedOutputContract(
        stage="writer",
        name="draft",
        profile="contract_profile:typed-report@1",
        form="file",
        schema=None,
        media_type="text/markdown",
        required=True,
        max_bytes=32768,
        checks=(),
        digest={},
        facts=(),
        requires=(),
        set_by={},
        content_type="ai-engineer:evidence_report@1",
    )
    receipt = replace(
        report,
        name="registration",
        profile=None,
        form="receipt",
        media_type="application/json",
        content_type=None,
    )
    writer = stage("writer", outputs=(report, receipt))
    reader = stage(
        "scan",
        (
            GraphBinding(
                "draft",
                "from",
                ("writer.draft",),
                None,
                True,
                ("file",),
                NeedDecl(registered_by="proof"),
            ),
            GraphBinding(
                "proof",
                "from",
                ("writer.registration",),
                None,
                True,
                ("file",),
                NeedDecl(form="receipt"),
            ),
        ),
    )
    heads = {
        ("writer", "draft"): AcceptedHeadView(
            "writer", "draft", sha, len(data), "text/markdown", "rev3", 3
        ),
        ("writer", "registration"): AcceptedHeadView(
            "writer", "registration", hash_bytes(raw), len(raw), "application/json", "rev4", 1
        ),
    }
    fixture.plan = seal_plan(
        reader,
        Admit("scan", 1, 2, "agent"),
        (Incoming("writer", "accepted", False, (), ()),),
        heads,
        {},
        check_input_presence=True,
        graph_stages={"scan": reader, "writer": writer},
        source_attempts={"writer": 2},
        describe_inputs=True,
    )
    doc = encode_value(fixture.plan)
    digest = doc.pop("hash")
    fixture.comp = compose_step_two(fixture.cfg, SealedPlanRow(doc, digest, "config", 2))
    return fixture


async def deliver_pair(fixture):
    spec = await fixture.adapter.materialize(fixture.cfg, fixture.comp, None, fixture.unit, 1)
    delivery = await fixture.adapter.deliver(spec, fixture.plan)
    return await opening(fixture.custody, spec.ref, delivery.document)


def test_exact_registered_pair_can_be_delivered():
    fixture = report_pair({})
    assert "checked against proof" in fixture.comp.standing
    _, files = asyncio.run(deliver_pair(fixture))
    assert set(files) == {"/inputs/draft/draft", "/inputs/proof/registration"}


@pytest.mark.parametrize(
    "change",
    [
        {"checks_passed": False},
        {"checks_passed": 1},
        {"checks_passed": "true"},
        {"artifact.digest": hash_bytes(b"earlier")},
        {"served_revision": "rev2"},
        {"target": "effect:other@1"},
        {"evidence_ref": "missing"},
        {"artifact.tenant": "neighbor"},
        {"artifact.tenant": "neighbor", "operation.tenant": "neighbor"},
        {"target": "effect:other@1", "key": "rev3/effect:other@1"},
        {"operation.binding": "biotech-graph"},
        {"registration_state": "pending"},
        {"disposition": "refused"},
        {"artifact.id": "candidate-rev1"},
    ],
)
def test_mismatch_refused_before_opening(change):
    fixture = report_pair(change)
    with pytest.raises(ProviderRefused, match="REGISTRATION_UNVERIFIED"):
        asyncio.run(deliver_pair(fixture))


@pytest.mark.parametrize(
    "field",
    [
        None,
        "tenant",
        "application",
        "binding",
        "mc_tenant",
        "mc_application",
        "target",
        "content_types",
    ],
)
def test_no_delivery_outside_the_dispatcher_grant(field):
    fixture = report_pair({})
    fixture.adapter.registration = (
        replace(
            fixture.adapter.registration,
            **{field: ("other",) if field == "content_types" else "other"},
        )
        if field
        else None
    )
    with pytest.raises(ProviderRefused, match="REGISTRATION_UNVERIFIED"):
        asyncio.run(deliver_pair(fixture))
