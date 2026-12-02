"""Stable names for a run workflow and its Temporal visibility attributes."""

from hashlib import sha256
from uuid import UUID

RUN_WORKFLOW = "mc.run.v2"


def derive_run_workflow_id(installation: str, application: str, run_id: UUID) -> str:
    return f"mc/{installation}/{application}/run/{run_id}"


def name_task_queue(installation: str, queue_class: str) -> str:
    return f"mc.{installation}.{queue_class}"


def shorten_address(address: str) -> str:
    if len(address) <= 255:
        return address
    return address[:180] + "#" + sha256(address.encode()).hexdigest()[:16]


def build_labels(run_id: UUID, address: str, kind: str) -> dict[str, str]:
    return {"McRun": str(run_id), "McAddress": shorten_address(address), "McKind": kind}
