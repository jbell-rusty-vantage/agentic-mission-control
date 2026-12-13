"""Deliver frozen, tenant-scoped terminal exports from the work process."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
from typing import Any, cast
from uuid import UUID, uuid4

import httpx

from mission_control.adapters.knowledge.operations import KnowledgeOperations
from mission_control.adapters.local.export_routes import ExportRoute, ExportRoutes
from mission_control.adapters.postgres.scope import LoginPool, Scope, in_transaction
from mission_control.adapters.postgres.wrappers import functions
from mission_control.application.ports.blob_custody_port import BlobBytes
from mission_control.domain.agents.candidate_contract import candidate_checks_passed
from mission_control.domain.engine.canonical_json import hash_bytes, hash_canonical
from mission_control.domain.surface.edge_types import TenantId

Observation = tuple[str, dict[str, Any]]


async def application_delivery(
    client: httpx.AsyncClient,
    route: ExportRoute,
    row: dict[str, Any],
    body: bytes,
    recovery: bool,
) -> Observation:
    if route.bearer_file is None:
        raise ValueError("Application export needs its installed credential")
    token = route.bearer_file.read_text(encoding="utf-8").strip()
    if not token:
        raise ValueError("Application export credential is empty")
    key = row["key"]
    headers = {"Idempotency-Key": key, "Authorization": "Bearer " + token}
    payload = {
        "run_id": row["run"],
        "terminal_position": row["terminal_position"],
        "export": row["export"],
        "target": route.effect,
        "as": row["target"].removeprefix("application/"),
        "revision_id": row["revision_id"],
        "hash": row["hash"],
        "size": row["size"],
        "media_type": row["media_type"],
        "guards": row["guards"],
        "body_base64": base64.b64encode(body).decode("ascii"),
    }
    digest = hash_canonical(payload)
    via = "dispatch"
    if recovery:
        via = "probe"
        response = await client.get(route.url, headers=headers, params={"key": key})
        if response.status_code == 404 and response.json() == {"state": "absent", "key": key}:
            via = "dispatch_after_absence"
    if via != "probe":
        response = await client.post(
            route.url, headers=headers, json={**payload, "key": key, "input_hash": digest}
        )
    observed = response.json()
    if not isinstance(observed, dict) or (
        observed.get("key") != key or observed.get("input_hash") != digest
    ):
        return "reconciling", {"reason": "unmatched_receipt", "status": response.status_code}
    if observed.get("state") == "refused":
        return "refused", {"reason": observed.get("reason"), "key": key, "input_hash": digest}
    if (
        response.is_success
        and observed.get("state") == "confirmed"
        and observed.get("revision_id") == row["revision_id"]
        and observed.get("hash") == row["hash"]
        and all(
            isinstance(observed.get(k), str) and observed[k]
            for k in ("operation_id", "destination")
        )
    ):
        return "delivered", {
            **{
                k: observed[k]
                for k in (
                    "state",
                    "key",
                    "input_hash",
                    "operation_id",
                    "destination",
                    "revision_id",
                    "hash",
                )
            },
            "observed_via": via,
        }
    return "reconciling", {"reason": "unconfirmed_receipt", "status": response.status_code}


async def knowledge_delivery(
    client: httpx.AsyncClient, service: KnowledgeOperations, row: dict[str, Any], claim_bytes: bytes
) -> Observation:
    candidate = row.get("candidate_revision_id")
    registration = row.get("candidate_receipt") or {}
    if (
        not candidate
        or registration.get("outcome") != "applied"
        or (registration.get("details") or {}).get("servedRevision") != candidate
        or (registration.get("nativeReceiptRef") or {}).get("digest") != row["hash"]
        or (registration.get("effect") or {}).get("effectKey") != row.get("candidate_key")
    ):
        return "reconciling", {"reason": "awaiting_candidate_registration"}
    checks = registration["details"].get("postconditions")
    if not candidate_checks_passed(registration["details"].get("state"), checks):
        return "refused", {"reason": "candidate_postcondition", "revision": candidate}
    claims = json.loads(claim_bytes)
    payload = {
        "outputRevision": row["revision_id"],
        "candidateRevision": candidate,
        "bodyDigest": row["hash"],
        "claimsRevision": row["claims"]["revision_id"],
        "claims": claims,
        "evidence": row["stated"].get("evidence", []),
    }
    state, receipt = await service.invoke(
        client, row, "knowledge.apply", row["key"], row["key"], payload
    )
    if state != "applied":
        return state, receipt
    native = receipt.get("nativeReceiptRef") or {}
    details = receipt.get("details") or {}
    expected = {
        "servedRevision": row["revision_id"],
        "candidateRevision": candidate,
        "bodyDigest": row["hash"],
        "claimsRevision": row["claims"]["revision_id"],
        "claimsDigest": hash_canonical(claims),
        "captureId": "capture-" + row["revision_id"],
    }
    if (
        any(details.get(k) != v for k, v in expected.items())
        or native.get("kind") != "artifact"
        or native.get("version") != "evidence-report-admission.v1"
        or native.get("id") != expected["captureId"]
        or native.get("digest") != row["hash"]
        or native.get("tenant") != service.route["ks_tenant"]
        or native.get("binding") != service.route["binding"]
    ):
        return "reconciling", {"reason": "capture_receipt_mismatch"}
    return "delivered", receipt


class ExportPublisher:
    def __init__(self, routes: ExportRoutes, pool: LoginPool, custody: BlobBytes) -> None:
        self.routes = routes
        self.scope = Scope(TenantId(UUID(routes.tenant)), routes.application)
        self.pool = pool
        self.custody = custody
        self.knowledge = {
            name: KnowledgeOperations(route.knowledge)
            for name, route in routes.targets.items()
            if route.knowledge is not None
        }

    async def dispatch_one(
        self, client: httpx.AsyncClient, target: str, route: ExportRoute
    ) -> None:
        claim = uuid4()
        raw = await functions.claim_export_delivery(self.pool, self.scope, target, route.pin, claim)
        if raw is None:
            return
        row = cast(dict[str, Any], raw)
        key = UUID(row["key"])
        if row["target"] != target or row["pin"] != route.pin:
            raise ValueError("Claim does not belong to the installed route")
        source = row if target not in self.knowledge else row["claims"]
        body = await self.custody.get(self.scope.tenant, source["hash"])
        if len(body) != source["size"] or hash_bytes(body) != source["hash"]:
            raise ValueError("Sealed publication bytes changed")
        recovery = row["recovery"]

        async def handoff(pool: LoginPool) -> None:
            nonlocal recovery
            if not await functions.fence_export_delivery(pool, self.scope, key, claim):
                return
            probe_first = recovery
            # A serialization retry following I/O must recover the same key.
            recovery = True
            try:
                if target in self.knowledge:
                    state, receipt = await knowledge_delivery(
                        client, self.knowledge[target], row, body
                    )
                else:
                    state, receipt = await application_delivery(
                        client, route, row, body, probe_first
                    )
            except (httpx.RequestError, ValueError) as exc:
                state, receipt = "reconciling", {"reason": type(exc).__name__}
            if not await functions.finish_export_delivery(
                pool, self.scope, key, claim, state, receipt
            ):
                raise RuntimeError("Publication lease changed before settlement")

        await in_transaction(self.pool, handoff)

    async def run(self) -> None:
        async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=10) as client:
            while True:
                for target, route in self.routes.targets.items():
                    try:
                        await self.dispatch_one(client, target, route)
                    except Exception as exc:
                        # The durable claim expires. Credentials and content stay out of logs.
                        logging.getLogger(__name__).warning(
                            "Export to %s deferred (%s)", target, type(exc).__name__
                        )
                await asyncio.sleep(1)
