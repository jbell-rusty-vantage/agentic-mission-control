"""Resolve inventory before admission and drive a durable agentless call outside replay."""

from __future__ import annotations

import base64
import binascii
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any, Protocol

from mission_control.application.run.knowledge_port import (
    KnowledgeCall,
    KnowledgeFailure,
    KnowledgeOrigin,
    KnowledgePort,
)
from mission_control.domain.engine.canonical_json import Hash, hash_bytes, write_canonical
from mission_control.domain.engine.compiler.compile_types import GraphStage
from mission_control.domain.engine.compiler.knowledge_contracts import KnowledgeCatalog
from mission_control.domain.engine.sealed_plan import InputRef
from mission_control.domain.engine.unit_wire import UnitRef
from mission_control.domain.surface.edge_types import TenantId


class KnowledgeCustody(Protocol):
    async def put(
        self, tenant: TenantId, data: bytes, media_type: str, *, outside: bool = False
    ) -> Hash: ...


def digest(data: object) -> Hash:
    return hash_bytes(write_canonical(data))


@dataclass(frozen=True)
class PreparedKnowledge:
    stage: GraphStage
    inputs: dict[str, InputRef]
    record: dict[str, Any]


@dataclass(frozen=True)
class Collected:
    values: dict[str, Any]
    receipt: dict[str, Any]


@dataclass(frozen=True)
class PendingKnowledge:
    correlation: Hash


class KnowledgeStage:
    def __init__(self, catalog: KnowledgeCatalog, port: KnowledgePort, custody: KnowledgeCustody):
        self.catalog = catalog
        self.port = port
        self.custody = custody

    def origin(self, unit: UnitRef, spec: Mapping[str, Any], plan: Hash) -> KnowledgeOrigin:
        c = self.catalog
        if (
            c.tenant != str(unit.tenant)
            or unit.application != c.application
            or spec.get("application") != unit.application
            or spec.get("principal") != c.principal
            or spec.get("profile") != c.profile_hash
            or spec.get("grant") != c.grant_hash
            or spec.get("catalog") != c.catalog_hash
            or spec.get("purpose") != c.purpose
            or spec.get("route") not in c.routes
        ):
            raise KnowledgeFailure("KNOWLEDGE_BINDING_CHANGED")
        return KnowledgeOrigin(
            c.tenant,
            c.application,
            str(unit.run_id),
            unit.address,
            unit.attempt,
            plan,
            c.purpose,
            spec["route"],
        )

    async def read_file(self, origin: KnowledgeOrigin, file: dict[str, Any], limit: int) -> bytes:
        if (
            file.get("terms") != "project"
            or file.get("classification") not in {"outside", "internal"}
            or type(file.get("bytes")) is not int
            or not 0 <= file["bytes"] <= limit
            or file.get("mediaType") != "text/plain"
        ):
            raise KnowledgeFailure("KNOWLEDGE_FILE_DENIED")
        answer = await self.port.request(
            KnowledgeCall(origin, "download", "notes", digest(["file", file]), {"file": file})
        )
        try:
            data = base64.b64decode(answer["content"], validate=True)
            data.decode("utf-8")
        except (KeyError, TypeError, binascii.Error, UnicodeError) as exc:
            raise KnowledgeFailure("KNOWLEDGE_FILE_INVALID") from exc
        if (
            answer.get("file") != file
            or hash_bytes(data) != file.get("digest")
            or len(data) != file["bytes"]
        ):
            raise KnowledgeFailure("KNOWLEDGE_FILE_INVALID")
        return data

    async def prepare(
        self, unit: UnitRef, stage: GraphStage, graph: Hash, previous: object = None
    ) -> PreparedKnowledge:
        spec = stage.kind_fields.get("knowledge_scope")
        if not isinstance(spec, dict):
            raise KnowledgeFailure("KNOWLEDGE_SCOPE_MISSING")
        plan = digest({"graph": graph, "address": stage.address, "binding": spec})
        origin = self.origin(unit, spec, plan)
        key = digest(
            [
                "prepare",
                origin.tenant,
                origin.application,
                origin.run,
                origin.address,
                origin.attempt,
                origin.generation,
                plan,
            ]
        )
        # The sealed graph and attempt rederive the preparation key after response loss.
        tenant = TenantId(unit.tenant)
        await self.custody.put(
            tenant,
            write_canonical({"key": key, "plan": plan, "attempt": unit.attempt}),
            "application/json",
        )
        args = {"inputs": spec["inputs"]}
        if previous is not None:
            if not isinstance(previous, dict) or previous.get("plan") != plan:
                raise KnowledgeFailure("KNOWLEDGE_PRIOR_PLAN")
            args["previous"] = previous["snapshot"]
        packet = await self.port.request(KnowledgeCall(origin, "prepare", "inventory", key, args))
        payload = {k: packet.get(k) for k in ("head", "watermark", "items")}
        if (
            packet.get("digest") != digest(payload)
            or not isinstance(packet.get("items"), dict)
            or set(packet["items"]) != {s["binding"] for s in spec["inputs"]}
            or not all(
                isinstance(packet.get(k), str) and packet[k]
                for k in ("packetId", "head", "watermark")
            )
        ):
            raise KnowledgeFailure("KNOWLEDGE_PACKET_INVALID")
        snapshot = {k: packet[k] for k in ("packetId", "head", "watermark", "digest")}
        if isinstance(previous, dict) and snapshot != previous.get("snapshot"):
            raise KnowledgeFailure("KNOWLEDGE_PACKET_CHANGED")
        inputs = {}
        omitted = set()
        sources = []
        for request in spec["inputs"]:
            name = request["binding"]
            row = packet["items"][name]
            revision = None
            outside = False
            if row["state"] == "missing":
                if request["required"]:
                    raise KnowledgeFailure("KNOWLEDGE_REQUIRED")
                omitted.add(name)
                continue
            if row["state"] == "abstained":
                data = ("Abstained: " + str(row["reason"])[:128]).encode()
            elif row["state"] == "held":
                offer = self.catalog.offers[request["offer"]]
                data = await self.read_file(origin, row["file"], offer["output"]["maxBytes"])
                revision = row["revision"]
                outside = row["file"]["classification"] == "outside"
            else:
                raise KnowledgeFailure("KNOWLEDGE_PACKET_INVALID")
            stored = await self.custody.put(tenant, data, "text/plain", outside=outside)
            if stored != hash_bytes(data):
                raise KnowledgeFailure("KNOWLEDGE_FILE_INVALID")
            virtual = "@ks:" + name
            inputs[virtual] = InputRef(virtual, stored, len(data), "text/plain")
            sources.append({"name": name, "hash": stored, "revision": revision})
        record = {
            "plan": plan,
            "preparation": key,
            "snapshot": snapshot,
            "scope": spec,
            "sources": sources,
            "inventory": packet["items"],
        }
        return PreparedKnowledge(
            replace(stage, bindings=tuple(b for b in stage.bindings if b.name not in omitted)),
            inputs,
            record,
        )

    async def collect(
        self, unit: UnitRef, plan: dict[str, Any], config: dict[str, Any], *, cancel: bool = False
    ) -> Collected | PendingKnowledge | None:
        record = plan["knowledge"]
        scope = record["scope"]
        origin = self.origin(unit, scope, record["plan"])
        offer = self.catalog.select(scope["operation"])
        if (
            not offer
            or scope != config["knowledge"]
            or offer["kind"] == "propose"
            or "stage" not in offer["placements"]
        ):
            raise KnowledgeFailure("KNOWLEDGE_NOT_ADMITTED")
        sources = list(record["sources"])
        known = {s["name"] for s in sources}
        for entry in plan["entries"]:
            if entry["binding"] in known:
                continue
            for source in entry["sources"]:
                if source["hash"]:
                    sources.append(
                        {
                            "name": entry["binding"],
                            "hash": source["hash"],
                            "revision": source.get("revision_id"),
                        }
                    )
        request = {
            "snapshot": record["snapshot"],
            "params": scope["params"],
            "placement": "stage",
            "inputs": sources,
        }
        key = digest(["submit", record["preparation"], offer["id"], request])
        call = KnowledgeCall(origin, "submit", offer["id"], key, request)
        if cancel:
            await self.port.request(replace(call, action="cancel", payload={"byKey": True}))
            return None
        pending = await self.port.request(call)
        if (
            pending.get("contract") != offer["contract"]
            or not pending.get("operationId")
            or not pending.get("semantic")
        ):
            raise KnowledgeFailure("KNOWLEDGE_RECEIPT_MISMATCH")
        status = replace(call, action="status", payload={"operationId": pending["operationId"]})
        reply = await self.port.request(status)
        if reply.get("operationId") != pending["operationId"]:
            raise KnowledgeFailure("KNOWLEDGE_RECEIPT_MISMATCH")
        if reply["state"] == "pending":
            return PendingKnowledge(digest([key, pending["operationId"]]))
        if (
            reply.get("contract") != offer["contract"]
            or reply.get("semantic") != pending["semantic"]
        ):
            raise KnowledgeFailure("KNOWLEDGE_RECEIPT_MISMATCH")
        output = offer["output"]
        if reply["state"] == "completed":
            data = await self.read_file(origin, reply["file"], output["maxBytes"])
            text = data.decode()
        elif reply["state"] == "abstained":
            text = "Abstained: " + str(reply["reason"])[:128]
        else:
            raise KnowledgeFailure(str(reply.get("reason", "KNOWLEDGE_REFUSED")))
        usage = await self.port.request(replace(status, action="usage"))
        receipt = {
            "snapshot": record["snapshot"],
            "purpose": origin.purpose,
            "operation": offer["id"],
            "request": key,
            "semantic": pending["semantic"],
            "id": pending["operationId"],
            "receipt": reply["receipt"],
            "usage": usage,
            "state": reply["state"],
            "reused": reply.get("reused"),
        }
        return Collected({output["name"]: text}, receipt)
