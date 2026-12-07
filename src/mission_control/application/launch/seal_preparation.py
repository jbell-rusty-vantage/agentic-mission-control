"""Prepare all referenced bytes before the Launch gate opens the seal transaction (04 A1)."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Literal, Protocol, cast

from mission_control.application.authoring.draft_check import Blobs, Submission
from mission_control.application.authoring.world_reader import CatalogReads
from mission_control.domain.agents.agent_configuration import (
    ConfigDefect,
    build_agent_config,
    encode_agent_config,
    follows_lines,
    plan_lines,
)
from mission_control.domain.catalog.catalog_items import MAX_REFS
from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.engine.compiler.compile_types import Address, CatalogItem
from mission_control.domain.engine.compiler.manifest_parse import read_manifest
from mission_control.domain.engine.compiler.manifest_types import Ref
from mission_control.domain.engine.compiler.yaml_document import ParsedDocument
from mission_control.domain.engine.scheduler.state import RunId
from mission_control.domain.engine.sealed_plan import InputRef
from mission_control.domain.launch.launch_types import (
    EffectiveRunConfiguration,
    LaunchPlan,
    LaunchSettings,
)
from mission_control.domain.launch.plan_rendering import render_plan
from mission_control.domain.launch.run_configuration import (
    build_configuration,
    canonical_bytes,
    check_inputs,
    decode_configuration,
    input_bytes,
)
from mission_control.domain.surface.edge_types import CallContext, JsonValue
from mission_control.domain.surface.edge_types import TenantId as BlobTenant


class SealBlobs(Blobs, Protocol):
    async def get(self, tenant: BlobTenant, digest: str) -> bytes: ...


@dataclass(frozen=True)
class PreparedSeal:
    config: EffectiveRunConfiguration
    document_hash: Hash
    plan_hash: Hash
    plan: LaunchPlan
    blob_hashes: tuple[Hash, ...]


@dataclass(frozen=True)
class InvalidInputs:
    issues: tuple[tuple[Literal["missing", "unknown"], str], ...]


async def prepare_seal(
    out: Submission,
    manifest: bytes,
    inputs: Mapping[str, JsonValue],
    call: CallContext,
    run_id: RunId,
    date: str,
    settings: LaunchSettings,
    catalog: CatalogReads,
    blobs: SealBlobs,
    previous_hash_reader: Callable[[], Awaitable[Hash | None]],
) -> PreparedSeal | InvalidInputs:
    resolved = out.result.resolved
    if resolved is None:
        raise ValueError("sealed submission must have a resolved graph")
    declared = {name: contract.required for name, contract in resolved.inputs.outputs.items()}
    issues = check_inputs(declared, inputs)
    if issues:
        return InvalidInputs(issues)
    input_refs = []
    for name in sorted(inputs):
        data, media = input_bytes(inputs[name])
        digest = await blobs.put(call.tenant, data, media)
        input_refs.append(InputRef(name, digest, len(data), media))

    async def put_json(value: object) -> Hash:
        return await blobs.put(call.tenant, canonical_bytes(value), "application/json")

    entries = tuple(out.lock.entries.values())
    refs = tuple(dict.fromkeys(entry.exact for entry in entries))
    generation = None
    items: dict[Ref, CatalogItem] = {}
    for start in range(0, len(refs), MAX_REFS):
        batch = await catalog.read_items(
            call.tenant, call.catalog_principal, refs[start : start + MAX_REFS]
        )
        if generation is not None and batch.generation != generation:
            raise RuntimeError("catalog generation changed between sealed configuration batches")
        generation = batch.generation
        items.update(batch.items)
    for entry in entries:
        if entry.exact not in items:
            raise ConfigDefect("item_missing", entry.exact)
        if items[entry.exact].hash != entry.hash:
            raise ConfigDefect("hash", entry.exact)
    stage_hashes: dict[Address, Hash] = {}
    leaves: list[str] = []
    rules: list[str] = []
    for address in out.graph.order:
        stage = out.graph.stages[address]
        if stage.kind == "agent":
            cfg = build_agent_config(stage, out.lock, items)
            stage_hashes[address] = await blobs.put(
                call.tenant, encode_agent_config(cfg), "application/json"
            )
            lines = plan_lines(cfg, address)
            leaves.extend(lines.leaves)
            rules.extend(lines.rules_and_hooks)
    parsed = read_manifest(manifest)
    if not isinstance(parsed, ParsedDocument):
        raise ConfigDefect("body")
    workflow = cast(Mapping[str, object], parsed.value["workflow"])
    rules.extend(follows_lines(cast(list[Mapping[str, JsonValue]], workflow.get("follows", []))))
    product = await put_json(out.result)
    config = build_configuration(
        out, run_id, product, stage_hashes, tuple(input_refs), date, settings
    )
    document = await put_json(config)
    previous_hash = await previous_hash_reader()
    previous = (
        decode_configuration(await blobs.get(call.tenant, previous_hash))
        if previous_hash is not None
        else None
    )
    plan = render_plan(config, previous, tuple(out.graph.order), tuple(leaves), tuple(rules))
    plan_hash = await put_json(plan)
    hashes = {
        document,
        product,
        plan_hash,
        *stage_hashes.values(),
        *(item.hash for item in input_refs),
    }
    return PreparedSeal(config, document, plan_hash, plan, tuple(sorted(hashes)))
