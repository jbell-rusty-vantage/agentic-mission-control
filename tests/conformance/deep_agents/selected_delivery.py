"""Receive selected JSON as a separate content-addressed blob (X-13; 06, A1)."""

import json

from mission_control.application.ports.provider_port import ProviderPort, SessionSpec
from mission_control.application.record.blob_custody import BlobCustody
from mission_control.domain.engine.canonical_json import hash_bytes, hash_canonical
from mission_control.domain.engine.compiler.compile_types import Address
from mission_control.domain.engine.compiler.manifest_types import JsonPointer
from mission_control.domain.engine.sealed_plan import PlanEntry, PlanSource, SealedPlan
from mission_control.domain.surface.edge_types import TenantId


async def verify_selected_delivery(
    adapter: ProviderPort, custody: BlobCustody, spec: SessionSpec
) -> tuple[PlanEntry, ...]:
    tenant = TenantId(spec.unit.tenant)
    raw = b'{"vendors" : {"b": 2, "a": 1}}'
    source_hash = await custody.put(tenant, raw, "application/json")
    source = PlanSource(
        "scan.report",
        Address("scan"),
        "accepted",
        "report",
        source_hash,
        len(raw),
        "application/json",
        "file",
    )
    entries = (
        PlanEntry("chosen", "from", JsonPointer("/vendors"), (source,)),
        PlanEntry("missing", "from", JsonPointer("/missing"), (source,)),
    )
    parts = {"address": spec.unit.address, "attempt": spec.unit.attempt, "entries": entries}
    plan = SealedPlan(Address(spec.unit.address), spec.unit.attempt, entries, hash_canonical(parts))
    delivery = await adapter.deliver(spec, plan)
    document = await custody.get(tenant, delivery.document)
    selected, absent = json.loads(document)["items"]
    expected = b'{"a":1,"b":2}'
    assert delivery.items == 2 and delivery.size == len(document)
    assert selected["source_hash"] == absent["source_hash"] == source_hash
    assert selected["source_size"] == absent["source_size"] == len(raw)
    assert selected["hash"] == hash_bytes(expected) and selected["hash"] != source_hash
    assert await custody.get(tenant, selected["hash"]) == expected
    assert (selected["size"], selected["media_type"], selected["path"]) == (
        len(expected),
        "application/json",
        "/inputs/chosen/report",
    )
    assert (
        absent["select"],
        absent["placement"],
        absent["hash"],
        absent["size"],
        absent["path"],
    ) == (
        "/missing",
        "absent",
        None,
        None,
        None,
    )
    return plan.entries


async def test_selected_delivery() -> None:
    from tests.conformance.providers.test_scripted_submission import case

    fixture = case([])
    spec = await fixture.adapter.materialize(fixture.cfg, fixture.comp, None, fixture.unit, 1)
    await verify_selected_delivery(fixture.adapter, fixture.custody, spec)
