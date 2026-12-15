"""Prepare all referenced bytes before the Launch gate opens the seal transaction (04 A1)."""

import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Literal, Protocol, cast

from jsonschema import Draft202012Validator

from mission_control.application.ports.blob_custody_port import BlobStore
from mission_control.application.ports.schema_workspace_port import (
    SchemaSliceUnavailable,
    SchemaWorkspacePort,
)
from mission_control.application.ports.world_port import CatalogReads
from mission_control.application.workflow.draft_compiler import Submission
from mission_control.domain.agents.agent_configuration import (
    ConfigDefect,
    EffectiveAgentConfig,
    LockedItems,
    build_agent_config,
    build_output_contracts,
    encode_agent_config,
    follows_lines,
    plan_lines,
    standing_text,
)
from mission_control.domain.agents.secret_names import secret_names
from mission_control.domain.catalog.catalog_items import MAX_REFS
from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.engine.compiler.compile_types import (
    Address,
    CatalogItem,
    GraphBinding,
)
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
from mission_control.domain.sandbox.sandbox_configuration import hosts_of
from mission_control.domain.sandbox.schema_workspace import SchemaWorkspace, read_bundle
from mission_control.domain.surface.edge_types import CallContext, JsonValue
from mission_control.domain.surface.edge_types import TenantId as BlobTenant


class SealBlobs(BlobStore, Protocol):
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
    issues: tuple[tuple[Literal["missing", "unknown", "schema", "too_large"], str], ...]


def binding_leaves(address: str, bindings: Sequence[GraphBinding]) -> list[str]:
    """What each stage receives and how it is placed, so an approver sees the data flow
    (2026-12-10: the plan named no binding). Placements as `orient` describes them."""
    out: list[str] = []
    for binding in bindings:
        for index, source in enumerate(binding.sources):
            if source in ("records", "navigation"):
                continue
            position = 0 if binding.form == "collect" else index
            given = binding.placements[position] if position < len(binding.placements) else None
            placement = given or "file"
            output = source.rsplit(".", 1)[-1]
            folder = (
                f"/{source.rsplit('.', 1)[0].rsplit('/', 1)[-1]}"
                if binding.form == "collect"
                else ""
            )
            path = f"/inputs/{binding.name}{folder}/{output}"
            where = {
                "inline": "inline, in its first message",
                "file": f"as the file {path}",
                "both": f"in its first message and as the file {path}",
                "reference": "by reference, opened with open_reference",
            }.get(placement, placement)
            out.append(f"Stage `{address}` receives `{source}` through `{binding.name}`: {where}.")
    return out


def ceiling_leaf(ceilings: Mapping[str, int]) -> str:
    """The run's money ceiling as words, or that it has none (2026-12-10: the plan's budget
    section stayed empty while `changed` named the ceiling)."""
    micros = ceilings.get("run_usd_micros")
    if micros is None:
        return "The run has no money ceiling."
    dollars = Decimal(micros) / 1_000_000
    return (
        f"The run has a money ceiling of USD {dollars.normalize():f}; start allocates it under "
        "the approving sponsor's money policy."
    )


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
    archive: JsonValue = None,
    memory_enabled: bool = True,
    previous_export: Callable[[str], Awaitable[InputRef | None]] | None = None,
    schema_workspaces: SchemaWorkspacePort | None = None,
) -> PreparedSeal | InvalidInputs:
    resolved = out.result.resolved
    if resolved is None:
        raise ValueError("sealed submission must have a resolved graph")
    declared = {name: contract.required for name, contract in resolved.inputs.outputs.items()}
    parsed = read_manifest(manifest)
    if not isinstance(parsed, ParsedDocument):
        raise ConfigDefect("body")
    workflow = cast(Mapping[str, object], parsed.value["workflow"])
    input_refs = []
    previous: dict[str, InputRef | None] = {}

    async def selected_export(export: str) -> InputRef | None:
        if export not in previous:
            previous[export] = await previous_export(export) if previous_export else None
        return previous[export]

    for entry in cast(list[dict[str, str]], workflow.get("inputs", [])):
        selector = entry.get("from")
        if selector is None:
            continue
        name = entry["name"]
        if not selector.startswith("previous.") or name in inputs:
            return InvalidInputs((("unknown", name),))
        prior = await selected_export(selector.removeprefix("previous."))
        if prior is not None:
            contract = resolved.inputs.outputs[name]
            if contract.max_bytes is not None and prior.size > contract.max_bytes:
                return InvalidInputs((("too_large", name),))
            if contract.media_type and prior.media_type != contract.media_type:
                return InvalidInputs((("schema", name),))
            if contract.schema is not None:
                try:
                    prior_value = json.loads(await blobs.get(call.tenant, prior.hash))
                except (ValueError, UnicodeError):
                    return InvalidInputs((("schema", name),))
                if not Draft202012Validator(dict(contract.schema.document)).is_valid(prior_value):
                    return InvalidInputs((("schema", name),))
            input_refs.append(replace(prior, name=name))
            declared[name] = False
    issues = check_inputs(declared, inputs)
    if issues:
        return InvalidInputs(issues)
    for export in out.graph.exports:
        if any(destination.changed_only for destination in export.publish):
            name = "@previous-export:" + export.name
            prior = await selected_export(export.name)
            if prior is None:
                digest = await blobs.put(call.tenant, b"null", "application/json")
                input_refs.append(InputRef(name, digest, 4, "application/json"))
            else:
                input_refs.append(replace(prior, name=name))
    # Validate every supplied value before storing any bytes. Presence and JSON null differ.
    decoded = {}
    for name in sorted(inputs):
        contract = resolved.inputs.outputs[name]
        value = inputs[name]
        # Reject a large envelope before allocating its decoded bytes. The precise check
        # below counts raw input bytes, including the final partial base64 group.
        if contract.media_type and contract.max_bytes is not None and isinstance(value, dict):
            encoded = value.get("base64")
            if isinstance(encoded, str) and len(encoded) > 4 * ((contract.max_bytes + 2) // 3):
                return InvalidInputs((("too_large", name),))
        if contract.schema is not None and not Draft202012Validator(
            dict(contract.schema.document)
        ).is_valid(value):
            return InvalidInputs((("schema", name),))
        try:
            data, media = input_bytes(value, media_type=contract.media_type)
        except ValueError:
            return InvalidInputs((("schema", name),))
        if contract.max_bytes is not None and len(data) > contract.max_bytes:
            return InvalidInputs((("too_large", name),))
        decoded[name] = data, media
    for name, (data, media) in decoded.items():
        digest = await blobs.put(call.tenant, data, media)
        input_refs.append(InputRef(name, digest, len(data), media))

    async def put_json(value: object) -> Hash:
        return await blobs.put(call.tenant, canonical_bytes(value), "application/json")

    slices: dict[str, SchemaWorkspace] = {}

    async def with_schema(cfg: EffectiveAgentConfig) -> EffectiveAgentConfig:
        """The stage's schema workspace cut once per scope, kept in custody, its digest sealed."""
        sandbox = cfg.sandbox
        wanted = sandbox.schema_workspace if sandbox is not None else None
        if sandbox is None or wanted is None:
            return cfg
        if wanted.scope not in slices:
            if schema_workspaces is None:
                raise ConfigDefect(
                    "schema_workspace", f"{wanted.scope}: no MC_SCHEMA_WORKSPACE_DIR"
                )
            try:
                data = await schema_workspaces.slice(wanted.scope)
                bundle = read_bundle(data)
            except SchemaSliceUnavailable as error:
                raise ConfigDefect("schema_workspace", str(error)) from error
            except ValueError as error:
                raise ConfigDefect("schema_workspace", f"{wanted.scope}: {error}") from error
            slices[wanted.scope] = SchemaWorkspace(
                wanted.scope,
                bundle=await blobs.put(call.tenant, data, "application/json"),
                files=len(bundle.files),
                contract=bundle.contract,
                fingerprint=bundle.fingerprint,
            )
        sealed = replace(slices[wanted.scope], mode=wanted.mode)
        return replace(cfg, sandbox=replace(sandbox, schema_workspace=sealed))

    entries = tuple(out.lock.entries.values())
    refs = tuple(dict.fromkeys(entry.exact for entry in entries))
    generation = None
    items: dict[Ref, CatalogItem] = {}
    for start in range(0, len(refs), MAX_REFS):
        batch = await catalog.read(call.tenant, call.catalog_viewer, refs[start : start + MAX_REFS])
        if generation is not None and batch.generation != generation:
            raise RuntimeError("catalog generation changed between sealed configuration batches")
        generation = batch.generation
        items.update(batch.items)
    for locked in entries:
        if locked.exact not in items:
            raise ConfigDefect("item_missing", locked.exact)
        if items[locked.exact].hash != locked.hash:
            raise ConfigDefect("hash", locked.exact)
    stage_hashes: dict[Address, Hash] = {}
    leaves: list[str] = []
    run_secrets: set[str] = set()
    run_hosts: set[str] = set()
    for export in out.graph.exports:
        for target in export.publish:
            leaves.append(
                f"Publish `{export.source}.{export.output}` after signed review by "
                f"`{', '.join(export.after)}` to `{target.target}` through `{target.effect}` "
                f"at binding `{target.pin}`"
                + (" on content change." if target.changed_only else ".")
            )
    rules: list[str] = []
    for address in out.graph.order:
        stage = out.graph.stages[address]
        leaves.extend(binding_leaves(address, stage.bindings))
        if any("records" in binding.sources for binding in stage.bindings):
            if archive is None:
                return InvalidInputs((("missing", "record_source"),))
            stamp = canonical_bytes(archive)
            if len(stamp) > 65536:
                return InvalidInputs((("too_large", "record_source"),))
            digest = await blobs.put(call.tenant, stamp, "application/json")
            input_refs.append(
                InputRef(f"@records:{address}", digest, len(stamp), "application/json")
            )
            leaves.append(
                f"Stage `{address}` receives the person-granted finished record {digest}."
            )
        if any("navigation" in binding.sources for binding in stage.bindings):
            stamp = canonical_bytes(
                {
                    "scope": "workflow_model",
                    "recipient": address,
                    "graph_hash": out.graph.hash,
                    "lock_hash": out.lock.hash,
                    "pins": [
                        {"ref": entry.exact, "hash": entry.hash}
                        for entry in sorted(entries, key=lambda entry: entry.exact)
                    ],
                    "stages": [
                        {"address": a, "kind": out.graph.stages[a].kind} for a in out.graph.order
                    ],
                }
            )
            if len(stamp) > 65536:
                raise ConfigDefect("navigation_snapshot_too_large")
            digest = await blobs.put(call.tenant, stamp, "text/plain")
            input_refs.append(InputRef(f"@navigation:{address}", digest, len(stamp), "text/plain"))
        knowledge = stage.kind_fields.get("knowledge_scope")
        if isinstance(knowledge, dict):
            leaves.append(
                f"Stage `{address}` reads a frozen knowledge packet for {knowledge['purpose']} "
                f"under {knowledge['catalog']} ({knowledge['route']})."
            )
            if stage.kind == "knowledge":
                pinned = LockedItems(out.lock, items)
                stage_hashes[address] = await put_json(
                    {"knowledge": knowledge, "outputs": build_output_contracts(stage, pinned)}
                )
                leaves.append(f"Run `{knowledge['operation']}` without a model session.")
                continue
        if stage.kind == "effect":
            pinned = LockedItems(out.lock, items)
            item = pinned.item(stage.kind_fields["effect"], "effect")
            stage_hashes[address] = await put_json(
                {
                    "effect": item.ref,
                    "pin": item.hash,
                    "target": item.body["target"],
                    "result": item.body.get("result"),
                    "status_probe": item.body.get("status_probe", False),
                    "outputs": build_output_contracts(stage, pinned),
                }
            )
            leaves.append(
                f"Stage `{address}` dispatches `{item.ref}` to `{item.body['target']}`. "
                + (
                    "Keyed status lookup is enabled."
                    if item.body.get("status_probe")
                    else "An ambiguous reply requires reconciliation by a person."
                )
            )
            continue
        if stage.kind == "operator":
            pinned = LockedItems(out.lock, items)
            item = pinned.item(stage.kind_fields["operator"], "operator")
            params = cast(dict[str, JsonValue], stage.kind_fields.get("params", {}))
            schema = None
            if item.body["implementation"] == "validate":
                schema_item = pinned.item(params.get("schema"), "schema")
                schema = schema_item.body["document"]
                params = {**params, "schema": schema_item.ref}
            stage_hashes[address] = await put_json(
                {
                    "operator": item.ref,
                    "pin": item.hash,
                    "item": item.body,
                    "params": params,
                    "schema": schema,
                    "outputs": build_output_contracts(stage, pinned),
                }
            )
            leaves.append(f"Stage `{address}` runs the admitted operator `{item.ref}`.")
        if stage.kind == "agent":
            cfg = await with_schema(build_agent_config(stage, out.lock, items))
            stage_hashes[address] = await blobs.put(
                call.tenant, encode_agent_config(cfg), "application/json"
            )
            lines = plan_lines(cfg, address)
            run_secrets.update(secret_names(cfg))
            run_hosts.update(hosts_of(cfg))
            leaves.extend(lines.leaves)
            rules.extend(lines.rules_and_hooks)
        elif stage.kind == "subgraph" and "graph_from" in stage.kind_fields:
            if out.world is None:
                raise ConfigDefect("body")
            stage_hashes[address] = await put_json(
                {
                    "host": resolved.stages[address],
                    "world": out.world,
                    "parent_hash": out.graph.hash,
                    "outputs": stage.outputs,
                }
            )
        elif stage.kind == "call":
            callee = items[Ref(str(stage.kind_fields["workflow"]))]
            stage_hashes[address] = await put_json(
                {"stage": stage, "callee": {**callee.body, "ref": callee.ref, "hash": callee.hash}}
            )
        elif stage.kind == "map" and stage.kind_fields.get("stagger"):
            from os.path import commonprefix

            configs = [
                build_agent_config(out.graph.stages[a], out.lock, items)
                for a in stage.children
                if out.graph.stages[a].kind == "agent"
            ]
            stagger_prefix = None
            if configs and len({cfg.model.hash for cfg in configs}) == 1:
                threshold = configs[0].model.body.get("cache_prefix_min_bytes")
                prefix = commonprefix([standing_text(cfg) for cfg in configs]).encode("utf-8")
                if isinstance(threshold, int) and len(prefix) > threshold:
                    from mission_control.domain.engine.canonical_json import hash_bytes

                    stagger_prefix = {
                        "prefix_hash": hash_bytes(prefix),
                        "prefix_bytes": len(prefix),
                        "minimum_bytes": threshold,
                        "model_hash": configs[0].model.hash,
                    }
            stage_hashes[address] = await put_json(
                {"outputs": stage.outputs, "stagger": stagger_prefix}
            )
        elif stage.kind in ("map", "subgraph", "loop", "checkpoint", "wait"):
            stage_hashes[address] = await put_json(stage)
    rules.extend(follows_lines(cast(list[Mapping[str, JsonValue]], workflow.get("follows", []))))
    product = await put_json(out.result)
    config = build_configuration(
        out,
        run_id,
        product,
        stage_hashes,
        tuple(input_refs),
        date,
        settings,
        memory_enabled,
        tuple(run_secrets),
        tuple(run_hosts),
    )
    document = await put_json(config)
    previous_hash = await previous_hash_reader()
    previous_config = (
        decode_configuration(await blobs.get(call.tenant, previous_hash))
        if previous_hash is not None
        else None
    )
    leaves.append(ceiling_leaf(out.graph.ceilings))
    plan = render_plan(config, previous_config, tuple(out.graph.order), tuple(leaves), tuple(rules))
    plan_hash = await put_json(plan)
    hashes = {
        document,
        product,
        plan_hash,
        *stage_hashes.values(),
        *(item.hash for item in input_refs),
        *(cut.bundle for cut in slices.values() if cut.bundle),
    }
    return PreparedSeal(config, document, plan_hash, plan, tuple(sorted(hashes)))
