"""Launch a single free quota stage and separately support unsigned user submissions."""

from __future__ import annotations

import base64
import time
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from tools.dev import runs, stack
from tools.dev.cloud_knowledge import EXPECTED
from tools.dev.cloud_stack import AUTHOR, CloudRefused, CloudStack, require, write_json

from mission_control.adapters.local.missionctl_profile import read_profile
from mission_control.domain.engine.canonical_json import hash_bytes, hash_canonical

# Only this byte string can enter the synthetic acceptance walk. No model stages or paid routes.
QUOTA = b"""manifest_version: 1
workflow:
  key: cloud-quota
  transfer: {profile: "transfer_profile:standard@1"}
  environment: {provider: "provider:deep_agents@0.7.43", model: "model:default@1"}
  stages:
    - key: quota
      kind: knowledge
      operation: "knowledge:quota_lookup@1"
      inputs:
        - name: evidence
          from: knowledge
          query: "quota_source@1"
          params: {path: "notes/quota.txt"}
      params: {question: "What is the shared Standard project quota for May 2 as known May 4?"}
      routes: free_only
"""
SECTIONS = (
    "changed",
    "brief",
    "stages",
    "leaves",
    "budget_and_forecast",
    "rules_and_hooks",
    "schedule",
    "hash",
)


def client(lab: CloudStack, *, reviewer: bool = False) -> runs.Client:
    """Choose the private task profile and require the matching local listener."""
    name = stack.INSTALLATION if reviewer else f"{stack.INSTALLATION}-{AUTHOR}"
    profile = read_profile(name, lab.folder / "home/.missionctl")
    require(
        profile.server == lab.env["MC_API_URL"]
        and profile.kind == ("owner" if reviewer else "agent"),
        "PROFILE_CHANGED",
    )
    return runs.Client(profile)


def _refused(caller: runs.Client, operation: str, fields: dict[str, Any], *codes: str) -> None:
    try:
        caller.call(operation, fields)
    except runs.Refused as error:
        require(bool(set(codes) & set(error.codes)), "UNEXPECTED_REFUSAL")
    else:
        raise CloudRefused("AUTHORITY_LEAK")


def _submit(
    author: runs.Client, document: bytes, inputs: dict[str, Any], *, proof: bool
) -> tuple[dict[str, Any], dict[str, Any]]:
    # MC derives a new workflow ID from the compose request ID. Bind both acts to the intent.
    intent = hash_canonical(["verify" if proof else "mission", hash_bytes(document), inputs])
    compose_id = uuid5(NAMESPACE_URL, "belllabs.cloud.compose/" + intent).hex
    draft = author.call("workflow_compose", {}, document, request_id=compose_id)
    require(draft["outcome"] == "passed" and draft["check"], "COMPOSE_REFUSED")
    checked = draft["check"]
    fields = {
        "workflow_id": checked["workflow_id"],
        "lock_hash": checked["lock"]["hash"],
        "inputs": inputs,
    }
    # A lost reply must recover the same run without conflating a human request and a test.
    request_id = uuid5(UUID(checked["workflow_id"]), intent).hex
    seal = author.call("launch_submit", fields, document, request_id=request_id)
    if proof:
        recovered = author.call("launch_submit", fields, document, request_id=request_id)
        require(recovered == seal, "SEAL_RECOVERY_FAILED")
    plan = author.call("launch_plan", {"run_id": seal["run_id"]})
    view = author.call("launch_approval", {"approval_id": seal["approval_id"]})
    require(
        all(
            plan[key] == view[key] == seal[key]
            for key in ("plan_hash", "configuration_hash", "run_id")
        )
        and plan["renderer_version"] == view["renderer_version"],
        "SEAL_MISMATCH",
    )
    return {**seal, "approval_state": view["state"]}, plan


def mission(lab: CloudStack, manifest: Path | None, inputs: Path | None) -> dict[str, Any]:
    """Submit with delegated rights. Never open the reviewer's profile in this path."""
    require(
        manifest is None or manifest.resolve().suffix in {".yaml", ".yml"}, "MANIFEST_YAML_REQUIRED"
    )
    require(inputs is None or inputs.resolve().suffix == ".json", "INPUT_JSON_REQUIRED")
    document = QUOTA if manifest is None else manifest.read_bytes()
    seal, plan = _submit(client(lab), document, runs.read_inputs([], inputs), proof=False)
    return {
        "runId": seal["run_id"],
        "approvalId": seal["approval_id"],
        "planHash": seal["plan_hash"],
        "configurationHash": seal["configuration_hash"],
        "rendererVersion": plan["renderer_version"],
        "manifestDigest": hash_bytes(document),
        "approval": seal["approval_state"],
        "started": False,
    }


def _prove_boundary(
    author: runs.Client, reviewer: runs.Client, seal: dict[str, Any], plan: dict[str, Any]
) -> None:
    decision = {key: seal[key] for key in ("configuration_hash", "approval_id", "plan_hash")}
    decision.update(renderer_version=plan["renderer_version"], answer="yes")
    fields = {"run_id": seal["run_id"]}
    _refused(author, "launch_start", fields, "APPROVAL_REQUIRED")
    _refused(author, "launch_approve", decision, "PERSON_ONLY")
    _refused(
        reviewer,
        "launch_approve",
        {**decision, "plan_hash": hash_canonical("changed")},
        "CONFIGURATION_MISMATCH",
    )
    require(author.call("run_show", fields)["status"] == "pending", "STARTED_WITHOUT_APPROVAL")
    answered = reviewer.call(
        "launch_approve", decision, request_id=uuid5(UUID(seal["approval_id"]), "approve").hex
    )
    require(answered["state"] == "approved", "TEST_APPROVAL_FAILED")


def _reopen(author: runs.Client, reviewer: runs.Client, run: str) -> dict[str, str]:
    fields = {"run_id": run}
    deadline = time.monotonic() + 150
    while True:
        view = author.call("run_show", fields)
        if view["status"] == "ended":
            break
        require(time.monotonic() < deadline, "RUN_TIMEOUT")
        time.sleep(1)
    require(view["accepted"] and view["result"] == "completed", "RUN_FAILED")
    units = author.call("run_units", fields)["units"]
    require(
        [(unit["address"], unit["attempt"]) for unit in units] == [("quota", 1)], "UNEXPECTED_UNITS"
    )
    locator = {**fields, "address": "quota", "attempt": 1, "output": "answer", "revision": 1}
    # A scoped catalog principal cannot read the approving person's custody.
    require(author.call("run_output_body", locator)["state"] == "absent", "AUTHORITY_LEAK")
    metadata = reviewer.call("run_output", locator)
    body = reviewer.call("run_output_body", locator)
    require(
        metadata["state"] == body["state"] == "available" and body["next_offset"] is None,
        "OUTPUT_ABSENT",
    )
    revision = metadata["revision"]
    data = base64.b64decode(body["data_base64"], validate=True)
    require(
        revision["revision_id"] == body["revision_ref"]
        and revision["revision"] == 1
        and len(data) == revision["size"] == body["total_bytes"]
        and hash_bytes(data) == revision["hash"] == body["hash"]
        and data == EXPECTED,
        "ANSWER_MISMATCH",
    )
    knowledge = revision["stated"]["knowledge"]
    charge = knowledge["usage"]["usage"]
    require(
        knowledge["operation"] == "quota_lookup@1"
        and knowledge["state"] == "completed"
        and knowledge["usage"]["settled"] is True
        and (
            (charge is None and bool(knowledge["reused"]))
            or (isinstance(charge, dict) and charge["micros"] == 0)
        )
        and knowledge["receipt"] == hash_canonical(["finish", knowledge["id"]]),
        "RECEIPT_MISMATCH",
    )
    return {
        "answerDigest": body["hash"],
        "operationId": knowledge["id"],
        "receipt": knowledge["receipt"],
    }


def verify(lab: CloudStack) -> dict[str, Any]:
    """Use the disposable launch walk's two synthetic actors only for the fixed quota stage."""
    require(lab.task.get("providerProfile") is None, "SYNTHETIC_ONLY")
    author = client(lab)
    changed = author.call("workflow_compose", {}, QUOTA.replace(b"free_only", b"paid"))
    require(changed["outcome"] != "passed", "ROUTE_NOT_GATED")
    seal, plan = _submit(author, QUOTA, {}, proof=True)
    reviewed = {key: plan[key] for key in (*SECTIONS, "configuration_hash", "renderer_version")}
    require(
        not plan["left_out"]
        and hash_canonical(reviewed) == seal["plan_hash"]
        and not plan["budget_and_forecast"]
        and not plan["rules_and_hooks"]
        and [
            (stage["address"], stage["kind"], stage["provider"], stage["model"])
            for stage in plan["stages"]
        ]
        == [("quota", "knowledge", None, None)],
        "PLAN_CHANGED",
    )
    run = seal["run_id"]
    fields = {"run_id": run}
    if seal["approval_state"] == "pending":
        _prove_boundary(author, client(lab, reviewer=True), seal, plan)
    else:
        require(seal["approval_state"] in {"approved", "used"}, "TEST_APPROVAL_REQUIRED")
    status = author.call("run_show", fields)["status"]
    if seal["approval_state"] == "used":
        require(status != "pending", "USED_APPROVAL")
    elif status != "ended":
        try:
            started = author.call("launch_start", fields, request_id=uuid5(UUID(run), "start").hex)
            require(
                started["decision_kind"] == "person"
                and (started["workflow"] == "started" or started["already_active"]),
                "START_REFUSED",
            )
        except runs.Refused as error:
            if (
                "RUN_NOT_PENDING" not in error.codes
                or author.call("run_show", fields)["status"] != "ended"
            ):
                raise
    reopened = _reopen(author, client(lab, reviewer=True), run)
    report = {
        "runId": run,
        "approvalId": seal["approval_id"],
        "planHash": seal["plan_hash"],
        "configurationHash": seal["configuration_hash"],
        **reopened,
        "manifestDigest": hash_bytes(QUOTA),
        "synthetic": True,
        "route": "free_only",
    }
    write_json(lab.folder / "verified.json", report)
    return report
