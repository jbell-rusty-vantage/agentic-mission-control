"""Prepare a group of continuations from an immutable, authorized point (15 §5.2).

A source is a provider point, or a signed review of a checkpoint that guards an export: the
entry `<checkpoint>/review:<round>` at the review's position, the checkpoint's attempt and the
round as its generation. A review restores the reviewed snapshot: its heads and settled units
are reused and only what comes after the review runs, with no provider thread to copy (15 §9.2
step 4).
"""

import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Any, Protocol
from uuid import UUID

from mission_control.application.control.receipt_refusals import refusal_for
from mission_control.application.ports.blob_custody_port import BlobBytes
from mission_control.application.refusals import RefusalFactory
from mission_control.domain.engine.canonical_json import hash_canonical, write_canonical
from mission_control.domain.json_value import JsonValue
from mission_control.domain.surface.edge_types import CallContext, Refusal

REVIEWED_SNAPSHOT = "reviewed snapshot"


@dataclass(frozen=True)
class ForkSource:
    run_id: UUID
    address: str
    attempt: int
    generation: int
    entry: str
    position: int


@dataclass(frozen=True)
class ForkVariant:
    name: str
    allocation: Mapping[str, str]
    instruction: str | None = None
    message: str | None = None
    predicted_tokens: int | None = None


@dataclass(frozen=True)
class ForkRequest:
    source: ForkSource
    variants: tuple[ForkVariant, ...]


@dataclass(frozen=True)
class ForkReply:
    receipt: Mapping[str, JsonValue]


class ForkRows(Protocol):
    async def fork_source(self, call: CallContext, source: ForkSource) -> dict[str, Any] | None: ...

    async def store_preview(
        self, call: CallContext, run_id: UUID, request_hash: str, plan_hash: str
    ) -> dict[str, Any] | None: ...


def _valid(request: ForkRequest) -> bool:
    variants = request.variants
    if not 1 <= len(variants) <= 16 or len({v.name for v in variants}) != len(variants):
        return False
    return all(
        re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", v.name)
        and (v.predicted_tokens is None or 0 <= v.predicted_tokens <= 2**31 - 1)
        and set(v.allocation) == {"USD"}
        and re.fullmatch(r"(?:0|[1-9][0-9]{0,9})(?:\.[0-9]{1,6})?", v.allocation["USD"])
        and all(
            value is None or 0 < len(value.encode()) <= 8192 for value in (v.message, v.instruction)
        )
        for v in variants
    )


def _address(definition: str, selected: list[str], concrete: list[str]) -> str:
    parts = definition.split("/")
    i = 0
    for left, right in zip(selected, parts, strict=False):
        if left != right:
            break
        i += 1
    # A structural ancestor means the whole container, while its children inherit the
    # selected key and iteration up to the first divergence in the definition path.
    end = 0
    for part in selected[:i]:
        end = concrete.index(part, end) + 1
    if i < len(parts):
        while end < len(concrete) and concrete[end].startswith(("item:", "iter:")):
            end += 1
    return "/".join(concrete[:end] + parts[i:])


def prepare(snapshot: dict[str, Any], variants: tuple[ForkVariant, ...]) -> dict[str, Any]:
    graph = snapshot["graph"]
    selected = snapshot["definition"]
    reviewed = snapshot["point"].get("kind") == REVIEWED_SNAPSHOT
    reasons = {selected: "resume selected checkpoint"}
    if reviewed:
        # The signed review stands; what follows it, and a containing stage's export, runs on.
        reasons = {
            name: "after the signed review"
            for name in graph["order"]
            if any(edge["source"] == selected for edge in graph["stages"][name]["incoming"])
        }
        if parent := selected.rpartition("/")[0]:
            reasons.setdefault(parent, "recompute containing export")
    # A container recomputes its export. A successor of that container then needs a
    # new result. This propagation never descends back into unchanged sibling keys.
    while True:
        count = len(reasons)
        for definition in tuple(reasons):
            parent = definition.rpartition("/")[0]
            if parent:
                reasons.setdefault(parent, "recompute containing export")
        for name in graph["order"]:
            if any(edge["source"] in reasons for edge in graph["stages"][name]["incoming"]):
                reasons.setdefault(name, "depends on a changed stage")
        if len(reasons) == count:
            break
    required = [
        {
            "address": _address(name, selected.split("/"), snapshot["address"].split("/")),
            "definition": name,
            "reason": reasons[name],
        }
        for name in graph["order"]
        if name in reasons
    ]
    source = {key: value for key, value in snapshot.items() if key not in {"graph", "prior_heads"}}
    proposals = []
    for variant in variants:
        diff = {
            k: v
            for k, v in asdict(variant).items()
            if k in {"instruction", "message"} and v is not None
        }
        price = snapshot.get("price_pin")
        estimate = None
        if price and variant.predicted_tokens is not None:
            estimate = {
                "source": "declared token forecast",
                "quantity": variant.predicted_tokens,
                "currency": "USD",
                "amount": str(Decimal(price["usd_per_token"]) * variant.predicted_tokens),
            }
        proposals.append(
            {
                "name": variant.name,
                "allocation": dict(variant.allocation),
                "diff": diff,
                "diff_hash": hash_canonical(diff),
                "authorization": "approve changed instruction" if diff else "verify exact coverage",
                "incremental_estimate": estimate,
                "price_pin": price,
            }
        )
    return {
        "source": source,
        "reuse": snapshot["prior_heads"],
        "frontier": required,
        "variants": proposals,
        "restore_level": source["point"]["kind"],
        "workspace_snapshot": source["point"].get("snapshot"),
    }


class ForkPlans:
    """Prepare the continuations of a run from a point its record shows.

    Used by: ControlHandlers. Calls: ForkRows, BlobBytes.
    """

    def __init__(self, rows: ForkRows, custody: BlobBytes, refusals: RefusalFactory) -> None:
        self.rows = rows
        self.custody = custody
        self.refusals = refusals

    async def preview(self, call: CallContext, request: ForkRequest) -> ForkReply | Refusal:
        src = request.source
        review = src.entry == f"{src.address}/review:{src.generation}"
        if (
            not _valid(request)
            or min(src.generation, src.position) < 1
            or src.attempt < (0 if review else 1)
        ):
            return self.refusals.make(
                "ACT_INVALID",
                reason="variants",
                why="The variants or the source point break the fork's rules: 1 to 16 named "
                "variants with USD allocations, and a point from its generation and position 1.",
            )
        snapshot = await self.rows.fork_source(call, src)
        if snapshot is None:
            return self.refusals.make(
                "FORK_POINT_UNAVAILABLE", why="The fork point is no longer in the run's record."
            )
        plan = prepare(snapshot, request.variants)
        digest = await self.custody.put(call.tenant, write_canonical(plan), "application/json")
        receipt = await self.rows.store_preview(call, src.run_id, hash_canonical(request), digest)
        refused = refusal_for(receipt, self.refusals)
        if refused is not None:
            return refused
        if receipt and receipt["state"] == "prepared":
            return ForkReply({**receipt, "plan": plan})
        return ForkReply(receipt or {})
