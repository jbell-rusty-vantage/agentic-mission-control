"""Authenticated K1 stable-key invocation and receipt recovery shared by MC workers."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote
from uuid import UUID, uuid4

import httpx
from joserfc import jwt
from joserfc.errors import JoseError
from joserfc.jwk import OKPKey

from mission_control.adapters.local.export_routes import verified_endpoint
from mission_control.adapters.local.local_issuer_keys import read_issuer_key
from mission_control.application.run.knowledge_port import KnowledgeCall, KnowledgeFailure
from mission_control.domain.engine.canonical_json import hash_bytes, write_canonical


def instant(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def invocation_failure(status: int, body: object) -> tuple[str, dict[str, Any]]:
    """Keep the supplier code and map explicit idempotency conflicts."""
    error = body if isinstance(body, dict) else {}
    code = error.get("code")
    if not isinstance(code, str):
        code = "KS_UNAVAILABLE"
    observed: dict[str, Any] = {"code": code, "status": status}
    if status >= 500:
        return "reconciling", observed
    if code in {"EFFECT_CONFLICT", "IDEMPOTENCY_CONFLICT"} or (
        code == "CONFLICT" and error.get("reason") == "idempotency"
    ):
        return "refused", {**observed, "mc_code": "CONTENT_CONFLICT"}
    if code in {
        "SCOPE_DENIED",
        "ORIGIN_MISMATCH",
        "SCHEMA_UNSUPPORTED",
        "INVALID_ENVELOPE",
        "BUDGET_EXHAUSTED",
        "UNSUPPORTED_MEDIA",
        "STALE_DECISION",
        "REVIEW_REQUIRED",
        "EXACT_REVISION_UNAVAILABLE",
        "INDEPENDENCE_UNPROVEN",
        "CANCELLED",
    }:
        return "refused", observed
    return "reconciling", observed


class WakeVerifier:
    """Verify an installed KS issuer before admitting a correlation hint to Temporal."""

    def __init__(self, grant: dict[str, Any]) -> None:
        self.grant = grant
        self.key = OKPKey.import_key(grant["public"])

    def verify(self, token: bytes, now: int) -> tuple[UUID, str, int, str]:
        try:
            decoded = jwt.decode(token, self.key, algorithms=["EdDSA"])
            body = decoded.claims
            expected = {
                "issuer",
                "audience",
                "tenant",
                "binding",
                "application",
                "project",
                "installation",
            }
            if (
                decoded.header.get("typ") != "ks-wake+jwt"
                or decoded.header.get("kid") != self.grant["public"]["kid"]
                or set(body)
                != expected
                | {"schema", "issued", "run", "address", "attempt", "request", "operation", "event"}
                or any(body[k] != self.grant[k] for k in expected)
                or body["schema"] != "ks.wake.v1"
                or type(body["issued"]) is not int
                or not now - 120 <= body["issued"] <= now + 5
                or type(body["attempt"]) is not int
                or body["attempt"] <= 0
                or not isinstance(body["address"], str)
                or not 0 < len(body["address"]) <= 900
                or any(p in {"", ".", ".."} for p in body["address"].split("/"))
                or not isinstance(body["request"], str)
                or not re.fullmatch(r"sha256:[0-9a-f]{64}", body["request"])
                or str(UUID(body["operation"])) != body["operation"]
                or body["event"] != hash_bytes(write_canonical(["finish", body["operation"]]))
            ):
                raise ValueError("correlation")
            pin = hash_bytes(write_canonical([body["request"], body["operation"]]))
            return UUID(body["run"]), body["address"], body["attempt"], pin
        except (JoseError, ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
            raise KnowledgeFailure("WAKE_DENIED") from exc


class KnowledgeOperations:
    def __init__(self, route: dict[str, Any]) -> None:
        self.route = route
        self.base = verified_endpoint(route["url"]).rstrip("/") + "/knowledge-operation/v2"
        key = read_issuer_key(Path(route["issuer_key_file"]))
        self.key = OKPKey.import_key(key)
        self.kid = key["kid"]

    def credential(
        self, operation: str, origin: dict[str, Any], dispatch: str, effect: dict[str, Any] | None
    ) -> str:
        """Issue a native credential. Only descriptor discovery may omit the effect."""
        if (effect is None) != (operation == "knowledge.describe"):
            raise KnowledgeFailure("SCOPE_DENIED")
        now = int(datetime.now(UTC).timestamp())
        claims = {
            "typ": "ks-knowledge-operation+jwt",
            "iss": origin["issuer"],
            "aud": self.route["audience"],
            "sub": origin["subject"],
            "jti": str(uuid4()),
            "iat": now,
            "nbf": now,
            "exp": now + 180,
            "tenant": origin["tenantId"],
            "application": origin["applicationId"],
            "binding": self.route["binding"],
            "origin": origin,
            "operations": [operation],
            "effect": None
            if effect is None
            else {k: effect[k] for k in ("effectKey", "boundEffectDigest")},
            "dispatchId": dispatch,
            "recovery": None,
        }
        return jwt.encode(
            {"alg": "EdDSA", "kid": self.kid, "typ": "ks-knowledge-operation+jwt"},
            claims,
            self.key,
            algorithms=["EdDSA"],
        )

    def workflow_credential(self, call: KnowledgeCall) -> str:
        """Sign every attempt, including discovery, custody and recovery, with a unique nonce."""
        route = self.route
        unit = call.origin
        if (
            unit.tenant != route["mc_tenant"]
            or unit.application != route["mc_application"]
            or unit.purpose != route["purpose"]
            or unit.route not in route["routes"]
            or not unit.address
            or unit.attempt < 1
            or unit.generation < 1
        ):
            raise KnowledgeFailure("SCOPE_DENIED")
        now = datetime.now(UTC)
        seconds = int(now.timestamp())
        typ = "ks-knowledge-workflow+jwt"
        claims = {
            "typ": typ,
            "iss": route["issuer"],
            "aud": route["audience"],
            "sub": route["subject"],
            "jti": str(uuid4()),
            "dispatchId": str(uuid4()),
            "iat": seconds,
            "nbf": seconds,
            "exp": seconds + 120,
            "tenant": route["ks_tenant"],
            "application": route["ks_application"],
            "binding": route["binding"],
            "protocol": "ks.knowledge_workflow.v1",
            "catalog": route["catalog_hash"],
            "profile": route["profile_hash"],
            "project": route["project"],
            "action": call.action,
            "operation": call.operation,
            "logicalKey": call.key,
            "requestHash": hash_bytes(write_canonical(call.payload)),
            "plan": unit.plan,
            "purpose": unit.purpose,
            "address": unit.address,
            "revision": unit.revision,
            "route": unit.route,
            "principal": route["principal"],
            "origin": {
                "kind": "mission_invocation",
                "installationId": route["ks_installation"],
                "applicationId": route["ks_application"],
                "tenantId": route["ks_tenant"],
                "issuer": route["issuer"],
                "subject": route["subject"],
                "recoveryAuthorityRef": None,
                "invocationId": str(uuid4()),
                "authenticatedAt": instant(now),
                "mission": {
                    "missionId": unit.run,
                    "runId": unit.run,
                    "operationId": hash_bytes(write_canonical(unit.address)),
                    "activationId": None,
                    "operationAttempt": unit.attempt,
                    "executionGeneration": unit.generation,
                    "lane": "knowledge",
                },
            },
        }
        return jwt.encode(
            {"alg": "EdDSA", "kid": self.kid, "typ": typ}, claims, self.key, algorithms=["EdDSA"]
        )

    async def request(self, call: KnowledgeCall) -> dict[str, Any]:
        token = self.workflow_credential(call)
        try:
            async with httpx.AsyncClient(
                timeout=12, trust_env=False, follow_redirects=False
            ) as client:
                response = await client.post(
                    self.base + "/workflow",
                    content=write_canonical(call.payload),
                    headers={
                        "Authorization": "Bearer " + token,
                        "Content-Type": "application/json",
                    },
                )
                if len(response.content) > 1_600_000:
                    raise KnowledgeFailure("REPLY_TOO_LARGE")
                result = response.json()
        except (httpx.HTTPError, ValueError) as error:
            raise KnowledgeFailure("KS_UNAVAILABLE", True) from error
        if not isinstance(result, dict):
            raise KnowledgeFailure("INVALID_REPLY")
        if not response.is_success:
            _, details = invocation_failure(response.status_code, result)
            raise KnowledgeFailure(
                str(details.get("mc_code", details["code"])),
                response.status_code >= 500 or response.status_code in {408, 429},
            )
        return result

    async def invoke(
        self,
        client: httpx.AsyncClient,
        row: dict[str, Any],
        operation: str,
        key: str,
        request_id: str,
        payload: dict[str, Any],
    ) -> tuple[str, dict[str, Any]]:
        route = self.route
        encoded = write_canonical(payload)
        now = datetime.now(UTC)
        identity = {
            "kind": "mission_invocation",
            "installationId": route["ks_installation"],
            "applicationId": route["ks_application"],
            "tenantId": route["ks_tenant"],
            "issuer": route["issuer"],
            "subject": route["subject"],
            "recoveryAuthorityRef": None,
            "mission": {
                "missionId": row["run"],
                "runId": row["run"],
                "activationId": None,
                "operationId": row["address"],
                "operationAttempt": row["attempt"],
                "executionGeneration": 1,
                "lane": "deep_agents",
            },
        }
        origin = {**identity, "invocationId": str(uuid4()), "authenticatedAt": instant(now)}
        payload_digest = hash_bytes(encoded)
        canonical = "kop-canonical-json.v1"
        effect = {
            "effectKey": key,
            "semanticPayloadDigest": payload_digest,
            "originatingOrigin": origin,
            "boundEffectDigest": hash_bytes(
                write_canonical(
                    {
                        "canonicalization": canonical,
                        "payloadDigest": payload_digest,
                        "originatingOrigin": identity,
                    }
                )
            ),
            "canonicalization": canonical,
        }
        lookup = await client.get(
            self.base + "/receipts/" + quote(key, safe=""),
            headers={
                "Authorization": "Bearer "
                + self.credential("receipt.get", origin, str(uuid4()), effect)
            },
        )
        if not lookup.is_success:
            return "reconciling", {"code": "KS_LOOKUP_UNAVAILABLE", "status": lookup.status_code}
        response = lookup.json()
        if not isinstance(response, dict):
            return "reconciling", {"code": "KS_LOOKUP_UNAVAILABLE"}
        if response.get("disposition") == "found":
            receipt = response.get("receipt")
        elif response.get("disposition") == "not_found":
            dispatch = str(uuid4())
            envelope = {
                "protocolVersion": "ks.knowledge_operation.v2",
                "requestId": request_id,
                "dispatchId": dispatch,
                "tenant": origin["tenantId"],
                "application": origin["applicationId"],
                "binding": route["binding"],
                "operation": operation,
                "effect": effect,
                "target": {"handle": None, "effectKey": None},
                "cancelRequestId": None,
                "input": {
                    "nativeContract": route["native_contract"],
                    "payloadDigest": payload_digest,
                    "payloadBytes": len(encoded),
                    "payloadRef": None,
                    "inlinePayload": payload,
                    "upstream": [],
                },
                "governors": {
                    "deadline": instant(now + timedelta(minutes=2)),
                    "maxItems": 128,
                    "partialResults": "forbid",
                    "budget": {"calls": 0, "tokens": 0, "costUsd": "0"},
                },
                "requiredCapabilities": [],
                "pinnedSchema": route["pinned_schema"],
                "issuedAt": instant(now),
            }
            result = await client.post(
                self.base + "/invoke",
                json=envelope,
                headers={
                    "Authorization": "Bearer "
                    + self.credential(operation, origin, dispatch, effect)
                },
            )
            if not result.is_success:
                try:
                    return invocation_failure(result.status_code, result.json())
                except ValueError:
                    return invocation_failure(result.status_code, None)
            receipt = result.json()
        else:
            return "reconciling", {"code": "UNRESOLVED_EFFECT"}
        if not isinstance(receipt, dict) or not isinstance(receipt.get("effect"), dict):
            return "reconciling", {"code": "RECEIPT_MISMATCH"}
        handle = receipt.get("handle")
        original = receipt["effect"].get("originatingOrigin")
        if (
            not isinstance(handle, dict)
            or handle.get("protocolVersion") != "ks.knowledge_operation.v2"
            or handle.get("tenant") != route["ks_tenant"]
            or handle.get("application") != route["ks_application"]
            or handle.get("binding") != route["binding"]
            or not isinstance(handle.get("operationId"), str)
            or not handle["operationId"]
            or not isinstance(original, dict)
            or {k: v for k, v in original.items() if k not in {"authenticatedAt", "invocationId"}}
            != identity
            or any(
                receipt["effect"].get(k) != v for k, v in effect.items() if k != "originatingOrigin"
            )
            or hash_bytes(write_canonical({k: v for k, v in receipt.items() if k != "digest"}))
            != receipt.get("digest")
        ):
            return "reconciling", {"code": "RECEIPT_MISMATCH"}
        if receipt.get("outcome") == "pending_dispatch":
            return "reconciling", receipt
        if receipt.get("outcome") != "applied":
            return "refused", receipt
        return "applied", receipt
