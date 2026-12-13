"""Verify an explicit registration obligation before creating a delivery or a model turn."""

import json
import re
from collections.abc import Mapping

from mission_control.application.ports.provider_port import ProviderRefused
from mission_control.domain.agents.candidate_contract import RegistrationRoute, candidate_shape
from mission_control.domain.engine.sealed_plan import PlanEntry, PlanSource, SealedPlan
from mission_control.domain.engine.unit_wire import UnitRef


def _whole(entry: PlanEntry | None, form: str) -> PlanSource:
    if entry is None or entry.form != "from" or entry.select is not None or len(entry.sources) != 1:
        raise ProviderRefused("REGISTRATION_UNVERIFIED", "binding")
    src = entry.sources[0]
    if (
        not src.unit
        or not src.revision_id
        or not src.hash
        or not src.source_attempt
        or src.contract is None
        or not src.contract.required
        or src.contract.form != form
    ):
        raise ProviderRefused("REGISTRATION_UNVERIFIED", "source")
    return src


def _match(report: PlanSource, receipt: PlanSource, raw: bytes, route: RegistrationRoute) -> None:
    if (
        report.contract is None
        or (shape := candidate_shape({"content_type": report.contract.content_type})) is None
        or report.contract.content_type not in route.content_types
        or shape.application != route.application
        or shape.binding != route.binding
        or (report.unit, report.source_attempt, report.source_run)
        != (receipt.unit, receipt.source_attempt, receipt.source_run)
        or report.revision_id == receipt.revision_id
    ):
        raise ProviderRefused("REGISTRATION_UNVERIFIED", "producer")
    try:
        doc = json.loads(raw)
    except (ValueError, RecursionError) as error:
        raise ProviderRefused("REGISTRATION_UNVERIFIED", "receipt") from error
    if not isinstance(doc, dict):
        raise ProviderRefused("REGISTRATION_UNVERIFIED", "receipt")
    ref = doc.get("artifact")
    operation = doc.get("operation")
    target = doc.get("target")
    if (
        not isinstance(ref, dict)
        or not isinstance(operation, dict)
        or operation.get("protocolVersion") != "ks.knowledge_operation.v2"
        or operation.get("application") != shape.application
        or not route.tenant
        or operation.get("tenant") != route.tenant
        or target != route.target
        or operation["tenant"] != ref.get("tenant")
        or operation.get("binding") != shape.binding
        or operation["binding"] != ref.get("binding")
        or ref.get("kind") != "artifact"
        or ref.get("version") != "evidence-report-candidate.v1"
        or ref.get("id") != f"candidate-{report.revision_id}"
        or ref.get("digest") != report.hash
        or doc.get("served_revision") != report.revision_id
        or not isinstance(target, str)
        or not re.fullmatch(r"effect:[a-z0-9][a-z0-9_-]*@[0-9][0-9a-z.]*", target)
        or doc.get("key") != f"{report.revision_id}/{target}"
        or not re.fullmatch(r"sha256:[0-9a-f]{64}", str(doc.get("evidence_ref")))
    ):
        raise ProviderRefused("REGISTRATION_UNVERIFIED", "revision")
    if (
        doc.get("disposition") != "applied"
        or doc.get("registration_state") != "restricted_candidate"
        or doc.get("checks_passed") is not True
    ):
        raise ProviderRefused("REGISTRATION_UNVERIFIED", "checks")


def verify_registration(
    plan: SealedPlan, receipts: Mapping[str, bytes], unit: UnitRef, route: RegistrationRoute | None
) -> None:
    if (
        route is None
        or route.mc_tenant != str(unit.tenant)
        or route.mc_application != unit.application
    ):
        raise ProviderRefused("REGISTRATION_UNVERIFIED", "route")
    # Only worker-issued receipt outputs from the sealed plan qualify. Never trust a
    # Markdown claim, JSON workflow input, or an unrelated previous accepted revision.
    by_name = {entry.binding: entry for entry in plan.entries}
    if not plan.verified_delivery or len(by_name) != len(plan.entries):
        raise ProviderRefused("REGISTRATION_UNVERIFIED", "plan")
    for entry in plan.entries:
        proof = entry.needs.registered_by if entry.needs else None
        if proof is not None:
            _match(
                _whole(entry, "file"),
                _whole(by_name.get(proof), "receipt"),
                receipts.get(proof, b""),
                route,
            )
