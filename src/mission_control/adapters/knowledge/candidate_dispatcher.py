"""Send an immutable MC candidate intent over ks.knowledge_operation.v2 under its target grant."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx

from mission_control.adapters.knowledge.operations import KnowledgeOperations
from mission_control.adapters.postgres.scope import LoginPool, Scope
from mission_control.adapters.postgres.wrappers.functions import (
    claim_output_candidate,
    settle_output_candidate,
)
from mission_control.application.record.blob_custody import BlobCustody
from mission_control.domain.agents.candidate_contract import (
    RegistrationRoute,
    candidate_errors,
    candidate_shape,
)
from mission_control.domain.engine.canonical_json import hash_bytes, write_canonical
from mission_control.domain.surface.edge_types import TenantId


class CandidateDispatcher:
    """Send intents for one MC tenant to its pinned KS installation and target."""

    def __init__(self, config: Path, pool: LoginPool, custody: BlobCustody) -> None:
        route = json.loads(config.read_bytes())
        self.route = route
        allowed = route.get("content_types", [route.get("content_type")])
        if (
            not isinstance(allowed, list)
            or not allowed
            or not all(isinstance(c, str) for c in allowed)
        ):
            raise ValueError("Candidate binding needs explicit content types")
        self.registration = RegistrationRoute(
            route["mc_tenant"],
            route["mc_application"],
            route["ks_tenant"],
            route["ks_application"],
            route["binding"],
            route["target"],
            tuple(allowed),
        )
        self.operations = KnowledgeOperations(route)
        self.scope = Scope(TenantId(UUID(route["mc_tenant"])), route["mc_application"])
        self.pool = pool
        self.custody = custody

    async def dispatch(
        self, client: httpx.AsyncClient, row: dict[str, Any]
    ) -> tuple[str, dict[str, Any]]:
        route = self.route
        content_type = row["intent"].get("content_type")
        shape = candidate_shape(row["intent"])
        if (
            row["intent"].get("audience") != "named_judges"
            or row["intent"].get("target") != route["target"]
            or row["registrationKey"] != f"{row['revision']}/{route['target']}"
            or content_type not in self.registration.content_types
            or shape is None
            or shape.application != route["ks_application"]
            or shape.binding != route["binding"]
            or route["native_contract"] != {"name": "evidence-report-candidate", "version": "v1"}
        ):
            return "refused", {"code": "SCOPE_DENIED", "reason": "candidate_binding"}
        if row["size"] > route["max_bytes"]:
            return "refused", {"code": "BUDGET_EXHAUSTED", "reason": "candidate_size"}
        data = await self.custody.get(self.scope.tenant, row["hash"])
        if len(data) != row["size"] or hash_bytes(data) != row["hash"]:
            return "refused", {"code": "INPUT_LOST", "reason": "candidate_body"}
        stated = row["stated"]
        if not isinstance(stated, dict) or next(
            candidate_errors(row["intent"], stated, data), None
        ):
            return "refused", {"code": "OUTPUT_INVALID", "reason": "candidate_fields"}
        payload = {
            "outputRevision": row["revision"],
            "contentType": content_type,
            "body": data.decode("utf-8"),
            "assertions": stated["assertions"],
            "facets": stated["facets"],
        }
        if "evidence" in stated:
            payload["evidence"] = stated["evidence"]
        state, receipt = await self.operations.invoke(
            client, row, "report.register", row["registrationKey"], row["revision"], payload
        )
        if state != "applied":
            return state, receipt
        payload_digest = hash_bytes(write_canonical(payload))
        details = receipt.get("details")
        native = receipt.get("nativeReceiptRef")
        if (
            not isinstance(details, dict)
            or not isinstance(native, dict)
            or details.get("state") != "restricted_candidate"
            or details.get("servedRevision") != row["revision"]
            or details.get("changeDigest") != payload_digest
            or native.get("kind") != "artifact"
            or native.get("id") != f"candidate-{row['revision']}"
            or native.get("version") != "evidence-report-candidate.v1"
            or native.get("digest") != row["hash"]
            or native.get("tenant") != route["ks_tenant"]
            or native.get("binding") != route["binding"]
            or details.get("contentType") != content_type
            or details.get("evidence") != stated.get("evidence")
            or details.get("topic") != stated["facets"].get("topic")
            or details.get("subjectEntity") != stated["facets"].get("subject_entity")
        ):
            return "reconciling", {"code": "RECEIPT_MISMATCH"}
        return "registered", receipt

    async def run(self) -> None:
        async with httpx.AsyncClient(timeout=8, trust_env=False, follow_redirects=False) as client:
            while True:
                await asyncio.sleep(1)
                claim = uuid4()
                try:
                    row = await claim_output_candidate(
                        self.pool, self.scope, self.route["target"], claim
                    )
                    if row is None:
                        continue
                    state, receipt = await self.dispatch(client, row)
                    await settle_output_candidate(
                        self.pool,
                        self.scope,
                        UUID(row["revision"]),
                        self.route["target"],
                        claim,
                        state,
                        receipt,
                    )
                except Exception as exc:
                    # Expiry releases the lease. Credentials and proposal bytes stay out of logs.
                    logging.getLogger(__name__).warning(
                        "KS candidate reconciliation deferred (%s)", type(exc).__name__
                    )
