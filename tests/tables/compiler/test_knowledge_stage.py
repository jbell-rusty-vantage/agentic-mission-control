"""Installed knowledge offers are required at compilation and sealed with the graph."""

from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from tests.tables.compiler.file_catalog import SeedCatalog
from tests.tables.compiler.test_compiler_table import (
    OWNER,
    TENANT,
    gather_world,
    read_provider_table,
    write_seed,
)

from mission_control.application.run.knowledge_port import KnowledgeCall, KnowledgeFailure
from mission_control.application.run.knowledge_stage import KnowledgeStage
from mission_control.domain.engine.canonical_json import Hash, hash_bytes, hash_canonical
from mission_control.domain.engine.compiler import Compiler, release_registries
from mission_control.domain.engine.compiler.knowledge_contracts import KnowledgeCatalog
from mission_control.domain.engine.expressions import CelExpressionEvaluator
from mission_control.domain.engine.unit_wire import UnitRef
from mission_control.domain.surface.edge_types import TenantId

SAMPLE = b"""manifest_version: 1
workflow:
  key: sample_count
  transfer: {profile: "transfer_profile:standard@1"}
  environment: {provider: "provider:deep_agents@latest", model: "model:default@latest"}
  stages:
    - key: known
      kind: knowledge
      operation: "knowledge:count_rows@1"
      inputs:
        - {name: evidence, from: knowledge,
           query: "sample_inventory@1", params: {path: "notes/source.txt"}}
      params: {question: "How many rows are in the public sample?"}
      routes: free_only
    - key: explain
      kind: agent
      instruction: Read the inventory then submit a report in one sentence.
      inputs:
        - {name: answer, from: known.answer}
        - {name: inventory, from: knowledge,
           query: "sample_inventory@1", params: {path: "notes/source.txt"}}
      outputs: [{name: report, form: text, media_type: text/plain, max_bytes: 128}]
"""


def grant() -> dict[str, Any]:
    offers = []
    for name, kind, placement, params in [
        ("sample_inventory@1", "read", "input", {"path": "path"}),
        ("count_rows@1", "compute", "stage", {"question": "string"}),
    ]:
        offers.append(
            {
                "id": name,
                "operation": name,
                "kind": kind,
                "nested": [],
                "placements": [placement],
                "params": params,
                "output": {"name": "answer", "mediaType": "text/plain", "maxBytes": 256},
                "routes": ["free_only"],
                "capability": "sample",
                "contract": hash_canonical(name),
            }
        )
    profile = hash_canonical("local")
    catalog = {
        "protocol": "ks.knowledge_workflow.v1",
        "version": "1.2.0",
        "application": "demo",
        "installation": "local",
        "profile": profile,
        "binding": "example",
        "offers": offers,
    }
    return {
        "catalog": catalog,
        "mc_tenant": TENANT,
        "mc_principal": OWNER,
        "ks_tenant": "demo_tenant",
        "principal": "delegated",
        "project": "sample",
        "issuer": "mc",
        "audience": "ks",
        "subject": "mc-worker",
        "mc_application": "mc",
        "purpose": "check",
        "ks_installation": "local",
        "ks_application": "demo",
        "binding": "example",
        "capabilities": ["sample"],
        "profile_hash": profile,
        "catalog_hash": hash_canonical(catalog),
        "routes": ["free_only"],
    }


def test_inventory_bindings(tmp_path: Path) -> None:
    settings = grant()
    offers = KnowledgeCatalog.load(settings)
    case = {"seed": "f0"}
    catalog = SeedCatalog(write_seed(tmp_path, case))
    table = read_provider_table(case)
    compiler = Compiler(release_registries(knowledge=offers), CelExpressionEvaluator())
    world = gather_world(compiler, SAMPLE, catalog, table)
    drafted = compiler.compile(SAMPLE, world, "draft")
    assert drafted.lock and drafted.graph, drafted.refusals
    locked = compiler.compile(
        SAMPLE, gather_world(compiler, SAMPLE, catalog, table, drafted.lock), "locked"
    )
    assert locked.graph
    assert locked.graph.hash == drafted.graph.hash
    stage = locked.graph.stages["known"]
    assert stage.bindings[0].sources == ("inputs.@ks:evidence",)
    assert [(out.name, out.form, out.max_bytes) for out in stage.outputs] == [
        ("answer", "text", 256)
    ]
    scope = stage.kind_fields["knowledge_scope"]
    assert isinstance(scope, dict)
    assert (
        scope["profile"] == settings["profile_hash"]
        and scope["catalog"] == settings["catalog_hash"]
    )
    assert scope["purpose"] == "check" and scope["route"] == "free_only"
    assert locked.graph.stages["explain"].bindings[1].sources == ("inputs.@ks:inventory",)
    for old, new in [
        (b"sample_inventory@1", b"sample_inventory@latest"),
        (b"sample_inventory@1", b"count_rows@1"),
        (b"notes/source.txt", b"../source.txt"),
        (b"params: {path", b"params: {extra: true, path"),
        (b"routes: free_only", b"routes: unapproved"),
        (b"count_rows@1", b"count_rows@9"),
        (b"kind: knowledge", b"kind: knowledge\n      principal: other"),
        (b"kind: knowledge", b"kind: knowledge\n      outputs: [{name: extra,form: text}]"),
        (b"from: known.answer", b"from: known.private"),
        (b"from: known.answer", b"from: known.answer, query: read@1, params: {}"),
    ]:
        bad = SAMPLE.replace(old, new)
        assert compiler.compile(
            bad, gather_world(compiler, bad, catalog, table), "draft"
        ).refusals, new
    for changed in [replace(offers, tenant="wrong"), replace(offers, principal="wrong"), None]:
        other = Compiler(release_registries(knowledge=changed), CelExpressionEvaluator())
        assert other.compile(SAMPLE, gather_world(other, SAMPLE, catalog, table), "draft").refusals
    for k in ["profile_hash", "catalog_hash", "ks_installation", "ks_application", "binding"]:
        with pytest.raises(ValueError, match="KNOWLEDGE_CATALOG_DRIFT"):
            KnowledgeCatalog.load({**settings, k: "other"})
    for k in ["ks_tenant", "principal", "project", "issuer", "audience", "subject"]:
        assert KnowledgeCatalog.load({**settings, k: "changed"}).grant_hash != offers.grant_hash
    with pytest.raises(ValueError, match="KNOWLEDGE_OFFER_INVALID"):
        KnowledgeCatalog.load({**settings, "capabilities": []})
    settings["catalog"]["offers"][0]["nested"] = ["propose"]
    settings["catalog_hash"] = hash_canonical(settings["catalog"])
    with pytest.raises(ValueError, match="KNOWLEDGE_OFFER_INVALID"):
        KnowledgeCatalog.load(settings)


class Port:
    def __init__(self) -> None:
        self.item: dict[str, Any] = {"state": "missing", "reason": "not_here"}
        self.calls: list[KnowledgeCall] = []

    async def request(self, call: KnowledgeCall) -> dict[str, Any]:
        self.calls.append(call)
        if call.action == "prepare":
            body = {"head": "D7", "watermark": "E40", "items": {"evidence": self.item}}
            return {
                "packetId": "b6be2f12-1563-491c-8549-86c78af54498",
                "digest": hash_canonical(body),
                **body,
            }
        if call.action == "download":
            return {"file": call.payload["file"], "content": "MTA="}
        raise AssertionError(call.action)

    async def put(
        self, tenant: TenantId, data: bytes, media_type: str, *, outside: bool = False
    ) -> Hash:
        return hash_bytes(data)


async def test_prepare_refuses_authority_drift_and_missing_bytes(tmp_path: Path) -> None:
    route = grant()
    catalog = KnowledgeCatalog.load(route)
    port = Port()
    ops = KnowledgeStage(catalog, port, port)
    case = {"seed": "f0"}
    compiler = Compiler(release_registries(knowledge=catalog), CelExpressionEvaluator())
    world = gather_world(
        compiler, SAMPLE, SeedCatalog(write_seed(tmp_path, case)), read_provider_table(case)
    )
    graph = compiler.compile(SAMPLE, world, "draft").graph
    assert graph
    stage = graph.stages["known"]
    unit = UnitRef(UUID(str(TENANT)), "mc", uuid4(), "known", 1)
    with pytest.raises(KnowledgeFailure, match="BINDING_CHANGED"):
        await ops.prepare(replace(unit, application="elsewhere"), stage, graph.hash)
    with pytest.raises(KnowledgeFailure, match="BINDING_CHANGED"):
        await KnowledgeStage(
            KnowledgeCatalog.load({**route, "project": "foreign"}), port, port
        ).prepare(unit, stage, graph.hash)
    assert not port.calls
    with pytest.raises(KnowledgeFailure, match="KNOWLEDGE_REQUIRED"):
        await ops.prepare(unit, stage, graph.hash)
    scope = stage.kind_fields["knowledge_scope"]
    assert isinstance(scope, dict)
    optional = {**scope, "inputs": [{**scope["inputs"][0], "required": False}]}
    absent = await ops.prepare(
        unit, replace(stage, kind_fields={"knowledge_scope": optional}), graph.hash
    )
    assert not absent.inputs and not absent.stage.bindings
    port.item = {"state": "abstained", "reason": "no_rows"}
    sealed = await ops.prepare(unit, stage, graph.hash)
    assert sealed.inputs["@ks:evidence"].hash == hash_bytes(b"Abstained: no_rows")
    retry = await ops.prepare(replace(unit, attempt=2), stage, graph.hash, sealed.record)
    assert (
        retry.record["snapshot"] == sealed.record["snapshot"] == port.calls[-1].payload["previous"]
    )
    assert retry.record["preparation"] != sealed.record["preparation"]
    port.item = {
        "state": "held",
        "revision": "rev1",
        "file": {
            "bytes": 2,
            "terms": "project",
            "classification": "outside",
            "mediaType": "text/plain",
            "digest": hash_bytes(b"11"),
        },
    }
    with pytest.raises(KnowledgeFailure, match="PACKET_CHANGED"):
        await ops.prepare(replace(unit, attempt=2), stage, graph.hash, sealed.record)
    with pytest.raises(KnowledgeFailure, match="FILE_INVALID"):
        await ops.prepare(unit, stage, graph.hash)
    assert port.calls[-1].action == "download"
