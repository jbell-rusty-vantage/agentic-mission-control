"""Stable names for a run workflow and its Temporal visibility attributes."""

from hashlib import sha256
from uuid import UUID

RUN_WORKFLOW = "mc.run.v2"
COMPUTE_KINDS = ("knowledge", "operator", "map", "loop", "subgraph", "effect")
UNIT_WORKFLOW = {"agent": "mc.unit.agent.v2", **dict.fromkeys(COMPUTE_KINDS, "mc.unit.compute.v1")}
QUEUE_OF_KIND = {"agent": "agent", **dict.fromkeys(COMPUTE_KINDS, "compute")}
UNIT_WORKFLOW["call"] = "mc.unit.call.v1"
QUEUE_OF_KIND["call"] = "compute"
# Persisted in callback histories created before the stable wait type was registered.
LEGACY_CALLBACK_WAIT = "mc.unit.callback-wait.v1"
UNIT_WORKFLOW["wait"] = "mc.unit.wait.v1"
QUEUE_OF_KIND["wait"] = "compute"


def derive_scope_workflow_id(run_workflow: str, prefix: str) -> str:
    return f"{run_workflow}/scope/{prefix}" if prefix else run_workflow


def derive_unit_workflow_id(run_workflow: str, address: str, attempt: int) -> str:
    return f"{run_workflow}/{address}/attempt:{attempt}"


def name_sibling_queue(own_queue: str, queue_class: str) -> str:
    return f"{own_queue.rsplit('.', 1)[0]}.{queue_class}"


def build_summary(address: str, attempt: int) -> str:
    text = f"{address.rsplit('/', 1)[-1]} · attempt {attempt}"
    return text.encode("utf-8")[:200].decode("utf-8", errors="ignore")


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
