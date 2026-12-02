"""Prepare all referenced bytes before the Launch gate opens the seal transaction (04 A1)."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Literal, Protocol, cast

from mission_control.application.authoring.draft_check import Blobs, Submission
from mission_control.application.authoring.world_reader import CatalogReads
from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.engine.compiler.compile_types import Address, PrincipalId, TenantId
from mission_control.domain.engine.compiler.manifest_types import Ref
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
    stand_in_for,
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

    models = {}
    for address in out.graph.order:
        stage = out.graph.stages[address]
        if stage.kind == "agent":
            model = stage.environment.values["model"].value
            if not isinstance(model, str):
                raise ValueError(f"stage {address} lacks an exact model reference")
            models[address] = Ref(model)
    items = await catalog.read_items(
        TenantId(str(call.tenant)),
        PrincipalId(str(call.subject)),
        tuple(sorted(set(models.values()))),
    )
    locked = {entry.exact: entry.hash for entry in out.lock.entries.values()}
    stand_ins: dict[Address, Hash] = {}
    for address, ref in models.items():
        item = items.items.get(ref)
        if item is None or item.hash != locked.get(ref):
            raise ValueError(f"model {ref} no longer matches the checked lock")
        stand_ins[address] = await put_json(
            stand_in_for(out.graph.stages[address], cast(Mapping[str, JsonValue], item.body))
        )
    product = await put_json(out.result)
    config = build_configuration(out, run_id, product, stand_ins, tuple(input_refs), date, settings)
    document = await put_json(config)
    previous_hash = await previous_hash_reader()
    previous = (
        decode_configuration(await blobs.get(call.tenant, previous_hash))
        if previous_hash is not None
        else None
    )
    plan = render_plan(config, previous, tuple(out.graph.order))
    plan_hash = await put_json(plan)
    hashes = {
        document,
        product,
        plan_hash,
        *stand_ins.values(),
        *(item.hash for item in input_refs),
    }
    return PreparedSeal(config, document, plan_hash, plan, tuple(sorted(hashes)))
