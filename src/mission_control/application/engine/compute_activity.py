"""Read a sealed compute plan and publish checked, engine-authored output revisions."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol, cast
from uuid import UUID, uuid4

from jsonpointer import JsonPointerException, resolve_pointer

from mission_control.application.engine.session_collaborators import EntrySubmitDesk, gate_gone
from mission_control.application.engine.unit_services import UnitServices
from mission_control.application.record.session_recorder import SessionRecorder
from mission_control.application.run.knowledge_port import KnowledgeFailure
from mission_control.application.run.knowledge_stage import KnowledgeStage, PendingKnowledge
from mission_control.domain.agents.agent_configuration import ConfigItem, ConfigOutput
from mission_control.domain.engine.canonical_json import (
    Hash,
    decode_value,
    hash_bytes,
    hash_canonical,
    write_canonical,
)
from mission_control.domain.engine.compiler.manifest_types import DeclaredFact
from mission_control.domain.engine.operator_contracts import OperatorFailure
from mission_control.domain.engine.operators import cache_key
from mission_control.domain.engine.unit_wire import UnitRef, UnitStart
from mission_control.domain.record.entry_types import EntryActor, StoredBody
from mission_control.domain.surface.edge_types import TenantId

ReadBlob = Callable[[str], Awaitable[bytes]]
ContainerHandler = Callable[[dict[str, Any], ReadBlob], Awaitable[dict[str, Any]]]
Runner = Callable[
    [dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any] | None],
    Awaitable[dict[str, Any]],
]


class ComputeCache(Protocol):
    async def claim(
        self,
        unit: UnitRef,
        key: Hash,
        pin: Hash,
        inputs: list[Hash],
        params: Hash,
        holder: UUID,
        script: bool,
    ) -> dict[str, Any]: ...
    async def finish(
        self,
        unit: UnitRef,
        key: Hash,
        holder: UUID,
        digest: Hash | None,
        failure: dict[str, Any] | None,
    ) -> bool: ...


@dataclass(frozen=True)
class ComputeContracts:
    outputs: tuple[ConfigOutput, ...]


def read_compute_contracts(raw: Sequence[dict[str, Any]]) -> ComputeContracts:
    values = []
    for out in raw:
        if "stage" in out:
            schema = out.get("schema")
            if out.get("checks"):
                raise OperatorFailure("/outputs", "container output checks were not sealed")
            values.append(
                ConfigOutput(
                    out["name"],
                    out["form"],
                    out.get("media_type"),
                    out.get("required", True),
                    out.get("standard", False),
                    ConfigItem(schema["ref"], schema["hash"], {"document": schema["document"]})
                    if schema
                    else None,
                    cast(
                        tuple[DeclaredFact, ...],
                        decode_value(tuple[DeclaredFact, ...], out.get("facts", [])),
                    ),
                    out.get("max_bytes"),
                    array_valued_rows=out.get("array_valued_rows", False),
                )
            )
        else:
            values.append(cast(ConfigOutput, decode_value(ConfigOutput, out)))
    return ComputeContracts(tuple(values))


async def record_compute_outputs(
    start: UnitStart,
    recorder: SessionRecorder,
    values: dict[str, Any],
    raw_contracts: Sequence[dict[str, Any]],
    receipt: dict[str, Any],
) -> None:
    contracts = read_compute_contracts(raw_contracts)
    desk = EntrySubmitDesk(contracts, set(), include_standard=True)
    tenant = TenantId(start.unit.tenant)
    checked = []
    for contract in contracts.outputs:
        if contract.name not in values:
            if contract.required:
                raise OperatorFailure("/result/" + contract.name, "missing required output")
            continue
        value = values[contract.name]
        media = contract.media_type or (
            "text/plain" if contract.form == "text" else "application/json"
        )
        if contract.form in {"file", "code_change", "receipt"}:
            if not isinstance(value, bytes):
                raise OperatorFailure("/result/" + contract.name, "expected original bytes")
            data = value
        elif contract.form == "text" and isinstance(value, str):
            data = value.encode()
        else:
            data = write_canonical(value)
        digest = hash_bytes(data)
        request = hash_canonical({"name": contract.name, "body": digest, "plan": start.plan_hash})
        answer = await desk.submit(
            "compute-" + contract.name,
            contract.name,
            digest,
            len(data),
            {},
            data,
            verified_form="receipt"
            if (
                start.kind == "effect"
                and contract.form == "receipt"
                and data == write_canonical(receipt["confirmation"])
            )
            else None,
        )
        if answer.refusals:
            first = answer.refusals[0]
            raise OperatorFailure(str(first.where), first.why)
        checked.append((contract, data, digest, media, request, answer))
    sink = recorder.sink(start.unit, 1, provider=None)
    for contract, data, digest, media, request, answer in checked:
        await recorder.custody.put(tenant, data, media)
        await sink.open_and_close(
            "output_submitted",
            ("compute-" + contract.name,),
            actor=EntryActor("engine", None),
            body=StoredBody(digest, len(data), media),
            facts={
                "name": contract.name,
                "facts": dict(answer.facts),
                "request_hash": request,
                "contract": {
                    "hash": hash_canonical(contract),
                    "checks": [dict(check) for check in answer.checks],
                    "stated": receipt,
                },
            },
        )
    await sink.flush()


async def _inputs(plan: dict[str, Any], get_blob: ReadBlob) -> tuple[dict[str, Any], list[Hash]]:
    inputs: dict[str, Any] = {}
    digests = []
    for entry in plan["entries"]:
        values: list[Any] = []
        hashes = []
        for source in entry["sources"]:
            if source["hash"] is None:
                if entry["form"] == "collect":
                    values.append({"source": source["binding_source"], "status": source["status"]})
                continue
            data = await get_blob(source["hash"])
            if len(data) != source["size"]:
                raise OperatorFailure("/inputs/" + entry["binding"], "sealed input size mismatch")
            media = source.get("media_type") or ""
            value = (
                json.loads(data)
                if media == "application/json" or media.endswith("+json")
                else data.decode()
            )
            if entry["select"] is not None:
                try:
                    value = resolve_pointer(value, entry["select"])
                except JsonPointerException as exc:
                    raise OperatorFailure(
                        "/inputs/" + entry["binding"], "missing selected path"
                    ) from exc
            values.append(value)
            # Equal bytes can be a text string or a JSON number/object. Hash the bound JSON value.
            hashes.append(hash_canonical(value))
        if entry["form"] == "collect":
            inputs[entry["binding"]] = values
            digests.append(hash_canonical(values))
        elif values:
            if len(values) != 1:
                raise OperatorFailure("/inputs/" + entry["binding"], "expected one sealed value")
            inputs[entry["binding"]] = values[0]
            digests.append(hashes[0])
    return inputs, digests


class ComputeActivity:
    def __init__(
        self,
        units: UnitServices,
        recorder: SessionRecorder,
        cache: ComputeCache,
        runner: Runner,
        containers: Mapping[str, ContainerHandler],
        effect: Callable[[UnitStart, dict[str, Any], dict[str, Any]], Awaitable[dict[str, Any]]]
        | None = None,
        knowledge: KnowledgeStage | None = None,
    ) -> None:
        self.units = units
        self.recorder = recorder
        self.cache = cache
        self.runner = runner
        self.containers = containers
        self.effect = effect
        self.knowledge = knowledge

    async def cancel_knowledge(self, start: UnitStart) -> None:
        if start.kind != "knowledge" or self.knowledge is None:
            return
        sealed = await self.units.read_plan(start.unit)
        if (
            sealed.plan_hash != start.plan_hash
            or sealed.configuration_hash != start.configuration_hash
        ):
            raise OperatorFailure("/plan", "configuration or plan hash mismatch")
        raw = await self.recorder.custody.get(
            TenantId(start.unit.tenant), Hash(start.configuration_hash)
        )
        if hash_bytes(raw) != start.configuration_hash:
            raise OperatorFailure("/plan", "configuration hash mismatch")
        try:
            await self.knowledge.collect(
                start.unit, dict(sealed.plan), json.loads(raw), cancel=True
            )
        except KnowledgeFailure as exc:
            if exc.retryable:
                raise
            raise OperatorFailure("/knowledge", exc.code) from exc

    async def run(self, start: UnitStart) -> str:
        unit = start.unit
        if gate_gone(await self.units.read_gate(unit)):
            return "stopped"

        async def read(digest: str) -> bytes:
            data = await self.recorder.custody.get(TenantId(unit.tenant), Hash(digest))
            if hash_bytes(data) != digest:
                raise OperatorFailure("/inputs", "custody hash mismatch")
            return data

        sealed = await self.units.read_plan(unit)
        if (
            sealed.plan_hash != start.plan_hash
            or sealed.configuration_hash != start.configuration_hash
        ):
            raise OperatorFailure("/plan", "configuration or plan hash mismatch")
        plan = dict(sealed.plan)
        config = json.loads(await read(start.configuration_hash))
        receipt: dict[str, Any] = {"plan_hash": start.plan_hash}
        try:
            if start.kind == "knowledge":
                if self.knowledge is None:
                    raise OperatorFailure("/knowledge", "No knowledge transport is installed")
                try:
                    collected = await self.knowledge.collect(unit, plan, config)
                except KnowledgeFailure as exc:
                    if exc.retryable:
                        raise
                    raise OperatorFailure("/knowledge", exc.code) from exc
                if isinstance(collected, PendingKnowledge):
                    return "pending:" + collected.correlation
                if collected is None:
                    raise OperatorFailure("/knowledge", "No result")
                values = collected.values
                receipt["knowledge"] = collected.receipt
            elif start.kind == "effect":
                if self.effect is None:
                    raise OperatorFailure("/effect", "No effect transport is installed")
                outputs = [out for out in config["outputs"] if not out.get("standard")]
                if any(
                    out["form"] != "receipt" or config.get("result") != "receipt" for out in outputs
                ):
                    raise OperatorFailure(
                        "/outputs", "The target lacks the sealed receipt contract"
                    )
                inputs, _ = await _inputs(plan, read)
                checked = await self.effect(start, config, inputs)
                if checked["state"] == "uncertain":
                    sink = self.recorder.sink(unit, 1, provider=None)
                    await sink.open_and_close(
                        "fault",
                        (1, "uncertain"),
                        actor=EntryActor("engine", None),
                        facts={
                            "kind": "uncertain",
                            "code": "EFFECT_UNCERTAIN",
                            "reason": write_canonical(checked).decode(),
                        },
                    )
                    await sink.flush()
                    return "uncertain"
                if checked["state"] != "confirmed":
                    raise OperatorFailure("/effect", "The target operation was not confirmed")
                values = {out["name"]: write_canonical(checked) for out in outputs}
                receipt["confirmation"] = checked
            elif start.kind in self.containers:
                values = await self.containers[start.kind](plan, read)
            else:
                inputs, digests = await _inputs(plan, read)
                item, params, pin = config["item"], config["params"], config["pin"]
                # Preserve the existing key for the schema's primary binding order. An alternate
                # order or optional binding can give identical bytes a different semantic role.
                names = list(inputs)
                fields = list(item["input_schema"].get("properties", {}))
                if names != fields[: len(names)]:
                    digests = [
                        hash_canonical([name, digest])
                        for name, digest in zip(names, digests, strict=True)
                    ]
                key_params = params
                if str(params.get("schema", "")).endswith("@latest"):
                    # Older seals retain the authored floating reference and the pinned body.
                    key_params = {**params, "schema": hash_canonical(config["schema"])}
                key = cache_key(pin, digests, key_params)
                holder = uuid4()
                claim = await self.cache.claim(
                    unit,
                    key,
                    pin,
                    digests,
                    hash_canonical(key_params),
                    holder,
                    item["implementation"] == "script",
                )
                status = claim["state"]
                if status == "busy":
                    raise RuntimeError("Operator cache key is being evaluated")
                if status == "uncertain":
                    return "uncertain"
                if status == "refused":
                    raise OperatorFailure(**claim["failure"])
                if status == "committed":
                    digest = claim["result_hash"]
                    values = json.loads(await read(digest))
                else:
                    try:
                        values = await self.runner(item, inputs, params, config["schema"])
                    except OperatorFailure as exc:
                        await self.cache.finish(
                            unit, key, holder, None, {"pointer": exc.pointer, "reason": exc.reason}
                        )
                        raise
                    data = write_canonical(values)
                    digest = await self.recorder.custody.put(
                        TenantId(unit.tenant), data, "application/json"
                    )
                    if not await self.cache.finish(unit, key, holder, digest, None):
                        raise RuntimeError("Operator claim moved before result commit")
                receipt.update(
                    operator=config["operator"],
                    pin=pin,
                    cache_key=key,
                    cache=status,
                    input_digests=digests,
                    params_hash=hash_canonical(key_params),
                    result_hash=digest,
                )
            contracts = plan.get("subgraph_contracts") or config["outputs"]
            if not isinstance(contracts, list) or not all(isinstance(c, dict) for c in contracts):
                raise OperatorFailure("/outputs", "invalid sealed compute contracts")
            await record_compute_outputs(
                start, self.recorder, values, cast(list[dict[str, Any]], contracts), receipt
            )
        except OperatorFailure as exc:
            sink = self.recorder.sink(unit, 1, provider=None)
            await sink.open_and_close(
                "fault",
                (1, "refused"),
                actor=EntryActor("engine", None),
                facts={
                    "kind": "refused",
                    "code": "OPERATOR_INVALID",
                    "reason": str(exc)[:512],
                },
            )
            await sink.flush()
            return "incomplete"
        return "complete"
