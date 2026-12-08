"""Read the exact recorded review round through its currently authorized person."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from uuid import UUID

from mission_control.application.authoring.operation_refusal import operation_refusal
from mission_control.domain.engine.canonical_json import hash_canonical
from mission_control.domain.engine.compiler.findings import Refusal
from mission_control.domain.engine.compiler.registry.compiler_registries import CompilerRegistries
from mission_control.domain.json_value import JsonValue
from mission_control.domain.surface.edge_types import CallContext, OperationEntry


@dataclass(frozen=True)
class PacketRequest:
    run_id: UUID
    address: str
    round: int


@dataclass(frozen=True)
class PacketReply:
    packet: Mapping[str, JsonValue]
    packet_hash: str


@dataclass(frozen=True)
class ReviewDecision:
    kind: str
    task: str
    round: int
    packet_hash: str
    decision_id: str
    purpose: str
    result_hash: str
    action: str
    payload: Mapping[str, JsonValue]


@dataclass(frozen=True)
class ReviewReply:
    receipt: Mapping[str, JsonValue]


def _payload(decision: ReviewDecision) -> bool:
    payload = decision.payload
    if decision.action == "accept":
        refs = payload.get("revisions")
        return (
            set(payload) == {"revisions"}
            and isinstance(refs, list)
            and all(isinstance(ref, str) for ref in refs)
        )
    if decision.action == "revise":
        return set(payload) == {"producer", "revision", "feedback"} and all(
            isinstance(v, str) and 0 < len(v.encode()) <= 8192 for v in payload.values()
        )
    if decision.action == "redo":
        return (
            {"producer", "initial_boundary"}
            <= set(payload)
            <= {"producer", "initial_boundary", "clean"}
            and all(isinstance(payload[key], str) for key in ("producer", "initial_boundary"))
            and isinstance(payload.get("clean", False), bool)
        )
    if decision.action == "edit_it_yourself":
        if set(payload) != {"parent", "expected_head", "edited_ref", "digest"} or not all(
            isinstance(v, str) for v in payload.values()
        ):
            return False
        try:
            for k in ("parent", "expected_head", "edited_ref"):
                UUID(str(payload[k]))
        except ValueError:
            return False
        return True
    if decision.action in ("stop", "go_back"):
        names = {"scope", "line", "cycle", "generation", "frontier_hash"}
        if decision.action == "go_back":
            names.add("stage")
        return (
            set(payload) == names
            and all(isinstance(payload[k], str) for k in names - {"cycle", "generation"})
            and all(
                type(payload[k]) is int and int(str(payload[k])) > 0
                for k in ("cycle", "generation")
            )
        )
    return False


def review_operation(
    resolve: Callable[
        [CallContext, UUID, str, UUID, UUID, ReviewDecision],
        Awaitable[Mapping[str, JsonValue] | None],
    ],
    wake: Callable[[str, UUID, str], Awaitable[None]],
) -> OperationEntry:
    async def act(call: CallContext, request: ReviewDecision) -> ReviewReply:
        actor_key = call.authority.get("passkey")
        act_ref = call.authority.get("act")
        if (
            call.transport != "page"
            or not isinstance(actor_key, str)
            or not isinstance(act_ref, str)
        ):
            return ReviewReply({"state": "fresh_assertion_required"})
        run, sep, address = request.task.partition("/")
        if not sep or not address or not 0 < request.round <= 2**31 - 1:
            return ReviewReply({"state": "invalid"})
        try:
            run_id, key, act_id = UUID(run), UUID(actor_key), UUID(act_ref)
        except ValueError:
            return ReviewReply({"state": "invalid"})
        if (
            request.kind != "checkpoint"
            or not _payload(request)
            or request.purpose != "checkpoint"
            or not 0 < len(request.decision_id) <= 128
            or hash_canonical({"action": request.action, "payload": request.payload})
            != request.result_hash
        ):
            return ReviewReply({"state": "invalid"})
        result = await resolve(call, run_id, address, key, act_id, request)
        if result and result.get("state") == "effective":
            await wake(call.application, run_id, str(result["scope"]))
        return ReviewReply(result or {"state": "ineligible"})

    return OperationEntry(
        "resolve_review",
        "act",
        frozenset({"person"}),
        True,
        ("mc.human-review",),
        "Checkpoint rounds",
        ReviewDecision,
        ReviewReply,
        "Resolve the displayed checkpoint round using an action signed on the person page.",
        None,
        frozenset({"page"}),
        None,
        act,
    )


def packet_operation(
    read: Callable[[CallContext, PacketRequest], Awaitable[PacketReply | None]],
    registries: CompilerRegistries,
) -> OperationEntry:
    async def show(call: CallContext, request: PacketRequest) -> PacketReply | Refusal:
        row = await read(call, request)
        return row or operation_refusal(registries, "RUN_NOT_FOUND")

    return OperationEntry(
        "read_task_round",
        "read",
        frozenset({"person"}),
        True,
        ("mc.human-review",),
        "Checkpoint rounds",
        PacketRequest,
        PacketReply,
        "Read the exact revisions frozen in a checkpoint round available to this reviewer.",
        None,
        frozenset({"api"}),
        None,
        show,
    )
