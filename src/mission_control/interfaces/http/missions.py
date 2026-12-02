"""Tenant-scoped manifest preflight and prerequisite operations."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from mission_control.application.authoring.manifest_service import (
    ManifestPermissionDenied,
    MissionManifestService,
)
from mission_control.application.prerequisites.service import UnknownPrerequisite
from mission_control.application.prerequisites.setup import (
    AttestRequest,
    ProbeUnavailable,
    SetupPlan,
    VerifyRequest,
    selected_profiles,
)
from mission_control.domain.prerequisites import EvidenceRefused
from mission_control.interfaces.http.mission_control import (
    MissionPrincipal,
    authorize_application,
    get_mission_principal,
    principal_request_scope,
)

router = APIRouter(prefix="/v1/applications/{application_id}", tags=["mission-manifests"])
MAX_MANIFEST_CHARS = 512_000


class ManifestBody(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    manifest_yaml: str = Field(min_length=1, max_length=MAX_MANIFEST_CHARS)


def get_manifest_service(
    application_id: str,
    request: Request,
    principal: Annotated[MissionPrincipal, Depends(get_mission_principal)],
) -> MissionManifestService:
    authorize_application(application_id, request, principal)
    registry = getattr(request.app.state, "mission_control_manifest_services", {})
    service = registry.get((principal.installation_id, application_id, principal.tenant_id))
    if not isinstance(service, MissionManifestService):
        raise HTTPException(status_code=503, detail={"code": "manifests_unavailable"})
    if service.request_scope != principal_request_scope(principal):
        raise HTTPException(status_code=503, detail={"code": "service_scope_mismatch"})
    return service


Principal = Annotated[MissionPrincipal, Depends(get_mission_principal)]
Service = Annotated[MissionManifestService, Depends(get_manifest_service)]


class SetupBody(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    target: str = Field(min_length=1, max_length=64)
    manifest_yaml: str | None = Field(default=None, max_length=MAX_MANIFEST_CHARS)


@router.post("/prerequisites:setup")
async def setup_owner(body: SetupBody, principal: Principal, service: Service) -> object:
    if "prerequisite.read" not in principal.actor.permissions:
        raise HTTPException(403, detail={"code": "unauthorized"})
    if service.owner_setup is None:
        raise HTTPException(503, detail={"code": "prerequisites_unavailable"})
    try:
        profiles = selected_profiles(body.target)
        if body.manifest_yaml is None:
            return await service.owner_setup.plan(service.request_scope, body.target)
        report = await service.preflight(
            body.manifest_yaml,
            actor_id=principal.actor.actor_id,
            permissions=principal.actor.permissions,
        )
        items = tuple(
            item
            for item in report.items
            if any(block.lane in profiles for block in item.prerequisite.blocks)
        )
        blockers = report.blockers or (() if items else ("manifest does not select this provider",))
        return SetupPlan(
            target=body.target,
            items=items,
            blockers=blockers,
            ready=not blockers and not any(item.assessment.blocking for item in items),
        )
    except ManifestPermissionDenied:
        raise HTTPException(403, detail={"code": "unauthorized"}) from None
    except ValueError as error:
        raise HTTPException(422, detail={"code": "invalid_setup", "message": str(error)}) from error


@router.post("/prerequisites/{prerequisite_id}:attest")
async def attest_owner(
    prerequisite_id: str, body: AttestRequest, principal: Principal, service: Service
) -> object:
    if "prerequisite.attest" not in principal.actor.permissions:
        raise HTTPException(403, detail={"code": "unauthorized"})
    if service.owner_setup is None:
        raise HTTPException(503, detail={"code": "prerequisites_unavailable"})
    try:
        return await service.owner_setup.attest(
            service.request_scope, prerequisite_id, body, actor_id=principal.actor.actor_id
        )
    except UnknownPrerequisite:
        raise HTTPException(404, detail={"code": "prerequisite_not_found"}) from None
    except ValueError:
        raise HTTPException(422, detail={"code": "attestation_refused"}) from None


@router.post("/prerequisites/{prerequisite_id}:verify")
async def verify_owner(
    prerequisite_id: str, body: VerifyRequest, principal: Principal, service: Service
) -> object:
    if "prerequisite.verify" not in principal.actor.permissions:
        raise HTTPException(403, detail={"code": "unauthorized"})
    if service.owner_setup is None:
        raise HTTPException(503, detail={"code": "prerequisites_unavailable"})
    try:
        return await service.owner_setup.verify(
            service.request_scope, prerequisite_id, body.definition_digest
        )
    except UnknownPrerequisite:
        raise HTTPException(404, detail={"code": "prerequisite_not_found"}) from None
    except ProbeUnavailable as error:
        raise HTTPException(503, detail={"code": error.code, "message": str(error)}) from error
    except EvidenceRefused as error:
        raise HTTPException(
            422, detail={"code": "verification_refused", "message": str(error)}
        ) from error


@router.post("/missions:preflight")
async def preflight_manifest(
    body: ManifestBody, response: Response, principal: Principal, service: Service
) -> dict[str, Any]:
    try:
        report = await service.preflight(
            body.manifest_yaml,
            actor_id=principal.actor.actor_id,
            permissions=principal.actor.permissions,
        )
    except ManifestPermissionDenied:
        raise HTTPException(status_code=403, detail={"code": "unauthorized"}) from None
    response.status_code = 200 if report.ready else 422
    return report.model_dump(mode="json")
