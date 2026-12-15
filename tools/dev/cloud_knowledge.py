"""Install the reviewed AI Engineer quota catalog and probe the signed workflow route."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from tools.dev.cloud_stack import CloudRefused, CloudStack, private_file, require, write_json

from mission_control.adapters.knowledge.operations import KnowledgeOperations, instant
from mission_control.adapters.local.local_issuer_keys import (
    generate_issuer_key,
    public_key_set,
    read_issuer_key,
)
from mission_control.application.run.knowledge_port import (
    KnowledgeCall,
    KnowledgeFailure,
    KnowledgeOrigin,
)
from mission_control.domain.engine.canonical_json import hash_canonical
from mission_control.domain.engine.compiler.knowledge_contracts import KnowledgeCatalog
from mission_control.domain.launch.launch_ids import agent_principal_id_for
from mission_control.domain.surface.edge_types import TenantId

# Worker descriptor over ten migrations. The 0.15.0 installer manifest has a different digest.
SCHEMA = {
    "name": "knowledge-verification-2.7.0",
    "version": "knowledge-verification.v2",
    "digest": "sha256:89d41a14a0a5a544039c5b566a406de506a5e8008f7c283cdf2272dc3f44c340",
}
ISSUER = {
    "issuer": "belllabs-mc",
    "audience": "knowledge-ai-engineer",
    "actor": "mc-worker",
    "principal": "cloud-author",
    "project": "cloud-quota",
    "purpose": "quota",
    "payer": "quota-test",
}
APPLICATION = "ai-engineer"
BINDING = "aiengineer-postgres"
ROUTES = ["free_only"]
EXPECTED = (
    b"Effective May 1, the Standard Responses API quota increases to 120 requests per minute "
    b"per project. Parallel agents share this pool."
)


def prepare_issuer(folder: Path) -> None:
    """Keep the signing key private to MC and hand KS the public set once."""
    _issuer(folder, install=True)


def _issuer(folder: Path, *, install: bool = False) -> None:
    key = folder / "knowledge-key.json"
    public = folder / "issuer.json"
    require(not key.is_symlink() and not public.is_symlink(), "STATE_LINK")
    if not key.exists():
        require(install and not public.exists(), "ISSUER_KEY_MISSING")
        write_json(key, generate_issuer_key())
    private_file(key)
    # The JWK library can return a stored public half even when the private
    # bytes have changed. Check the pair without minting a credential.
    document = read_issuer_key(key)
    raw = base64.b64decode(document["d"] + "=", altchars=b"-_", validate=True)
    derived = Ed25519PrivateKey.from_private_bytes(raw).public_key().public_bytes_raw()
    require(
        document.get("crv") == "Ed25519"
        and document.get("x") == base64.urlsafe_b64encode(derived).rstrip(b"=").decode("ascii"),
        "ISSUER_CHANGED",
    )
    expected = {**ISSUER, "jwks": public_key_set(document)}
    if public.exists():
        private_file(public)
        require(json.loads(public.read_bytes()) == expected, "ISSUER_CHANGED")
    else:
        require(install, "ISSUER_MISSING")
        write_json(public, expected)


def _offer(
    name: str, kind: str, placement: str, params: dict[str, str], output_name: str
) -> dict[str, Any]:
    output = {"name": output_name, "mediaType": "text/plain", "maxBytes": 4096}
    contract = {"id": name, "params": params, "output": output}
    return {
        **contract,
        "operation": name.split("@", maxsplit=1)[0],
        "kind": kind,
        "nested": [],
        "placements": [placement],
        "routes": ROUTES,
        "contract": hash_canonical(contract),
        "capability": "local_knowledge",
    }


def expected_catalog(tenant: str, installation: str) -> dict[str, Any]:
    """Derive the expected grant without taking a pin from a running server."""
    require(str(UUID(tenant)) == tenant and str(UUID(installation)) == installation, "KS_IDENTITY")
    profile = hash_canonical(
        {
            "application": APPLICATION,
            "installationId": installation,
            "binding": BINDING,
            "tenant": tenant,
            "project": ISSUER["project"],
            "release": SCHEMA["digest"],
            "policy": "cloud-quota@1",
        }
    )
    return {
        "protocol": "ks.knowledge_workflow.v1",
        "version": "1.2.0",
        "application": APPLICATION,
        "binding": BINDING,
        "installation": installation,
        "profile": profile,
        "offers": [
            _offer("quota_source@1", "read", "input", {"path": "path"}, "inventory"),
            _offer("quota_lookup@1", "compute", "stage", {"question": "string"}, "answer"),
        ],
    }


def workflow(lab: CloudStack) -> dict[str, Any]:
    """Refuse wrong release, component, tenant, issuer, scope, URL or offer."""
    _issuer(lab.folder)
    ready_file = lab.state / "ks/ready.json"
    private_file(ready_file)
    ready = json.loads(ready_file.read_bytes())
    task = lab.task
    tenant, installation = task["tenant"], task["installationId"]
    port = task["ksPort"]
    require(type(port) is int and 1024 <= port <= 65535, "KS_PORT")
    catalog = expected_catalog(tenant, installation)
    url = f"http://127.0.0.1:{port}"
    expected = {
        "release": task["release"],
        "check": "enforce",
        "url": url,
        "tenant": tenant,
        "installationId": installation,
        "application": APPLICATION,
        "binding": BINDING,
        "schema": SCHEMA,
        "pin": hash_canonical(catalog),
        "catalog": catalog,
        "profile": catalog["profile"],
    }
    for name, value in expected.items():
        require(ready.get(name) == value, f"KS_{name.upper()}_DRIFT")
    require(
        task.get("nativeProfile") in (None, "candidate")
        and ready.get("nativeProfile") == task.get("nativeProfile"),
        "NATIVE_GRANT_DRIFT",
    )
    route = {
        "url": url,
        "catalog": catalog,
        "catalog_hash": expected["pin"],
        "profile_hash": catalog["profile"],
        "capabilities": ["local_knowledge"],
        "routes": ROUTES,
        "issuer_key_file": str(lab.folder / "knowledge-key.json"),
        "mc_tenant": lab.seed["tenant"]["id"],
        "mc_application": APPLICATION,
        "mc_principal": str(
            agent_principal_id_for(TenantId(UUID(lab.seed["tenant"]["id"])), ISSUER["principal"])
        ),
        "subject": ISSUER["actor"],
        "ks_application": APPLICATION,
        "ks_tenant": tenant,
        "ks_installation": installation,
        "binding": BINDING,
        **{key: ISSUER[key] for key in ("issuer", "audience", "principal", "project", "purpose")},
    }
    KnowledgeCatalog.load(route)
    return route


async def describe_native(route: dict[str, Any]) -> dict[str, Any]:
    """Authenticate the installed component independently from the workflow service."""
    service = KnowledgeOperations(route)
    run = str(uuid4())
    origin = {
        "kind": "mission_invocation",
        "installationId": route["ks_installation"],
        "applicationId": route["ks_application"],
        "tenantId": route["ks_tenant"],
        "issuer": route["issuer"],
        "subject": route["subject"],
        "recoveryAuthorityRef": None,
        "invocationId": str(uuid4()),
        "authenticatedAt": instant(datetime.now(UTC)),
        "mission": {
            "missionId": run,
            "runId": run,
            "operationId": "describe",
            "activationId": None,
            "operationAttempt": 1,
            "executionGeneration": 1,
            "lane": "knowledge",
        },
    }
    token = service.credential("knowledge.describe", origin, str(uuid4()), None)
    async with httpx.AsyncClient(timeout=12, trust_env=False, follow_redirects=False) as client:
        reply = await client.get(
            service.base + "/describe", headers={"Authorization": "Bearer " + token}
        )
    require(reply.status_code == 200, "KS_DESCRIPTOR_DENIED")
    descriptor = reply.json()
    require(
        descriptor["application"] == APPLICATION
        and descriptor["binding"] == BINDING
        and descriptor["protocolVersions"] == ["ks.knowledge_operation.v2"]
        and "knowledge.describe" in descriptor["operations"]
        and descriptor["pinnedSchema"] == SCHEMA,
        "KS_DESCRIPTOR_DRIFT",
    )
    return descriptor


async def probe(route: dict[str, Any], *, negative: bool = False) -> None:
    """Check live KS with a workflow credential, including forbidden scopes on verification."""
    await describe_native(route)
    origin = KnowledgeOrigin(
        tenant=route["mc_tenant"],
        application=APPLICATION,
        run=str(uuid4()),
        address="quota",
        attempt=1,
        plan=hash_canonical(["describe", route["catalog_hash"]]),
        purpose=ISSUER["purpose"],
        route="free_only",
    )
    call = KnowledgeCall(
        origin, "describe", "catalog", hash_canonical(["describe", origin.run]), {}
    )
    response = await KnowledgeOperations(route).request(call)
    require(
        response == {"pin": route["catalog_hash"], "offers": route["catalog"]["offers"]},
        "KNOWLEDGE_CATALOG_DRIFT",
    )
    if negative:
        for delta in ({"ks_tenant": str(uuid4())}, {"catalog_hash": hash_canonical("stale")}):
            try:
                await KnowledgeOperations({**route, **delta}).request(call)
            except KnowledgeFailure as error:
                require(error.code == "SCOPE_DENIED", "UNEXPECTED_KS_REFUSAL")
            else:
                raise CloudRefused("KS_SCOPE_LEAK")


def files(route: dict[str, Any], *, native: bool) -> dict[str, dict[str, Any]]:
    """Keep workflow, candidate registration and terminal admission grants distinct."""
    bindings = {"workflow.json": route}
    if native:
        common = {
            key: route[key]
            for key in (
                "issuer",
                "audience",
                "issuer_key_file",
                "url",
                "binding",
                "mc_tenant",
                "mc_application",
                "ks_tenant",
                "ks_application",
                "ks_installation",
            )
        }
        common.update(pinned_schema=SCHEMA, max_bytes=32768)
        bindings["candidate.json"] = {
            **common,
            "subject": ISSUER["actor"],
            "target": "effect:rs1-candidate@1",
            "content_types": ["ai-engineer:evidence_report@2"],
            "native_contract": {"name": "evidence-report-candidate", "version": "v1"},
        }
        bindings["admission.json"] = {
            **common,
            "subject": "mc-publisher",
            "native_contract": {"name": "evidence-report-admission", "version": "v1"},
        }
        bindings["exports.json"] = {
            "tenant": route["mc_tenant"],
            "application": APPLICATION,
            "targets": {
                "knowledge": {
                    "effect": "effect:rs1-admission@1",
                    "binding_file": "admission.json",
                }
            },
        }
    return bindings


def check_files(lab: CloudStack, route: dict[str, Any], *, install: bool = False) -> None:
    """Persist an exact binding once, refusing unknown files and changed grants on retry."""
    native = lab.task.get("nativeProfile") == "candidate"
    expected = files(route, native=native)
    for name in files(route, native=True):
        path = lab.folder / name
        require(not path.is_symlink(), "STATE_LINK")
        if path.exists():
            private_file(path)
            require(
                name in expected and json.loads(path.read_bytes()) == expected[name],
                "KNOWLEDGE_BINDING_CHANGED",
            )
        elif name in expected:
            require(install, "BIND_REQUIRED")
            write_json(path, expected[name])
