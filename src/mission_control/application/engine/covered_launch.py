"""Build a child seal from a published configuration and one committed calling attempt."""

import json
from dataclasses import dataclass, replace
from typing import Protocol, cast
from uuid import UUID, uuid5

from jsonschema import Draft202012Validator

from mission_control.application.ports.blob_custody_port import BlobBytes
from mission_control.application.ports.run_ledger_port import RunLedgerPort
from mission_control.domain.engine.canonical_json import Hash, decode_value, hash_canonical
from mission_control.domain.engine.scheduler.state import RunId
from mission_control.domain.engine.sealed_plan import InputRef, PlanEntry
from mission_control.domain.engine.unit_wire import UnitRef, UnitStart
from mission_control.domain.launch.launch_types import ConfigurationHashes
from mission_control.domain.launch.plan_rendering import render_plan
from mission_control.domain.launch.run_configuration import canonical_bytes, decode_configuration
from mission_control.domain.surface.edge_types import TenantId


@dataclass(frozen=True)
class ChildSeal:
    run_id: UUID
    document: Hash
    plan: Hash
    hashes: ConfigurationHashes
    inputs: tuple[InputRef, ...]


class CoveredRows(Protocol):
    async def memory_enabled(self, unit: UnitRef) -> bool: ...

    async def start(self, parent: UnitStart, seal: ChildSeal) -> UUID: ...
    async def cancel(self, unit: UnitRef) -> UUID | None: ...


class CoveredInputRefused(ValueError):
    """The committed source does not satisfy its callee's frozen input contract."""


class CoveredLaunch:
    def __init__(self, rows: CoveredRows, ledger: RunLedgerPort, blobs: BlobBytes) -> None:
        self.rows = rows
        self.ledger = ledger
        self.blobs = blobs

    async def start(self, start: UnitStart) -> UUID:
        unit = start.unit
        tenant = TenantId(unit.tenant)
        plan = await self.ledger.unit_plan(unit)
        if start.kind != "call" or (start.plan_hash, start.configuration_hash) != (
            plan.plan_hash,
            plan.configuration_hash,
        ):
            raise ValueError("Covered launch requires the current sealed call plan")
        stage = json.loads(await self.blobs.get(tenant, start.configuration_hash))
        published = stage["callee"]
        source = decode_configuration(
            await self.blobs.get(tenant, published["configuration_document_hash"])
        )
        if source.hashes.hash != published["configuration_hash"]:
            raise ValueError("Published workflow configuration hash mismatch")
        product = json.loads(await self.blobs.get(tenant, source.stable.compile_product_hash))
        contracts = {port["name"]: port for port in published["inputs"]}
        entries = cast(
            tuple[PlanEntry, ...], decode_value(tuple[PlanEntry, ...], plan.plan["entries"])
        )
        inputs = []
        for entry in sorted(entries, key=lambda item: item.binding):
            if len(entry.sources) != 1 or entry.select is not None:
                raise CoveredInputRefused(f"Covered input {entry.binding} requires one revision")
            value = entry.sources[0]
            port = contracts[entry.binding]
            if (
                value.hash is None
                or value.size is None
                or value.size > port.get("max_bytes", value.size)
            ):
                raise CoveredInputRefused(
                    f"Covered input {entry.binding} is absent or exceeds its bound"
                )
            contract = product["resolved"]["inputs"]["outputs"][entry.binding]
            schema = contract.get("schema")
            if schema is not None:
                data = await self.blobs.get(tenant, value.hash)
                try:
                    content = json.loads(data) if port["form"] == "structured" else data.decode()
                except (UnicodeDecodeError, json.JSONDecodeError) as error:
                    raise CoveredInputRefused(f"Invalid encoding in {entry.binding}") from error
                if not Draft202012Validator(schema["document"]).is_valid(content):
                    raise CoveredInputRefused(
                        f"Covered input {entry.binding} does not satisfy its schema"
                    )
            inputs.append(InputRef(entry.binding, value.hash, value.size, value.media_type, value))
        values = tuple(inputs)
        if {name for name, port in contracts.items() if port["required"]} - {
            i.name for i in values
        }:
            raise CoveredInputRefused("Required published inputs are missing")
        child = uuid5(unit.run_id, f"covered/{unit.address}/{unit.attempt}")
        memory_enabled = source.per_run.memory_enabled and await self.rows.memory_enabled(unit)
        per_run = replace(
            source.per_run, run_id=RunId(child), inputs=values, memory_enabled=memory_enabled
        )
        per_hash = hash_canonical(per_run)
        whole = hash_canonical(
            {
                "version": source.version,
                "stable_hash": source.hashes.stable_hash,
                "per_run_hash": per_hash,
            }
        )
        hashes = ConfigurationHashes(source.hashes.stable_hash, per_hash, whole)
        config = replace(source, per_run=per_run, hashes=hashes)
        document = await self.blobs.put(tenant, canonical_bytes(config), "application/json")
        rendered = render_plan(config, None, tuple(product["graph"]["order"]))
        plan_blob = await self.blobs.put(tenant, canonical_bytes(rendered), "application/json")
        return await self.rows.start(start, ChildSeal(child, document, plan_blob, hashes, values))

    async def cancel(self, unit: UnitRef) -> UUID | None:
        return await self.rows.cancel(unit)
