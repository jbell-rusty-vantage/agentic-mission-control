"""Map membership, immutable addresses and original-key result dispositions."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from typing import Any, cast

from mission_control.domain.engine.compiler.compile_types import Address, GraphIR, GraphStage
from mission_control.domain.engine.scheduler.completion import settled
from mission_control.domain.engine.scheduler.decisions import DecidedView, Expand, NewUnit
from mission_control.domain.engine.scheduler.state import AcceptedHeadView, UnitView


class MapRefused(ValueError):
    pass


def encode_key(key: str) -> str:
    return "".join(
        chr(byte)
        if chr(byte).isascii() and (chr(byte).isalnum() or chr(byte) in "_-")
        else f"%{byte:02X}"
        for byte in key.encode()
    )


def validate_keys(rows: object, stage: GraphStage, instance: Address) -> list[dict[str, Any]]:
    if not isinstance(rows, list):
        raise MapRefused("MAP_INPUT_NOT_COLLECTION")
    if len(rows) > int(str(stage.kind_fields["max_items"])):
        raise MapRefused("MAP_ITEM_LIMIT")
    keys = set()
    for index, row in enumerate(rows):
        if not isinstance(row, dict) or not isinstance(row.get("key"), str) or not row["key"]:
            raise MapRefused(f"MAP_INVALID_KEY:{index}")
        key = row["key"]
        if key in keys:
            raise MapRefused(f"MAP_DUPLICATE_KEY:{index}")
        keys.add(key)
        for child in stage.children:
            suffix = child[len(stage.address) :]
            if len(f"{instance}/item:{encode_key(key)}{suffix}") > 900:
                raise MapRefused(f"ADDRESS_TOO_LONG:{index}")
    return sorted(rows, key=lambda row: row["key"].encode())


def expand_map(
    graph: GraphIR,
    unit: UnitView,
    refs: Sequence[Mapping[str, Any]],
    source: Mapping[str, object],
    width: int,
) -> Expand:
    stage = graph.stages[unit.stage]
    members = []
    children = []
    scopes: list[Address] = []
    split = len(refs) > width or bool(stage.kind_fields.get("own_scope"))
    for index, ref in enumerate(refs):
        if split and index % width == 0:
            scopes.append(Address(f"{unit.address}/scope:{len(scopes) + 1}"))
        key = ref["key"]
        prefix = f"{unit.address}/item:{encode_key(key)}"
        addresses = []
        for child in stage.children:
            address = Address(prefix + child[len(unit.stage) :])
            addresses.append(address)
            children.append(
                NewUnit(
                    address,
                    child,
                    graph.stages[child].kind,
                    unit.address,
                    ref,
                    scopes[-1] if scopes else unit.scope,
                )
            )
        members.append({"key": key, "prefix": prefix, "units": addresses})
    return Expand(
        unit.address,
        tuple(children),
        tuple(scopes),
        expansion={
            "members": members,
            "source": source,
            "product_hash": graph.hash,
            "width": width,
            "kind": "map",
        },
    )


def member_rows(
    unit: UnitView,
    view: DecidedView,
    *,
    include_outputs: bool = True,
    fenced_cancellations: bool = False,
) -> list[dict[str, Any]]:
    """A cancelled attempt can drain after its immutable gap is known on scheduler 4.

    Only a prior decision can fence an in-flight member. Preserve its pending guard,
    the settlement obligation and the run completion barrier. A late reply cannot
    create an accepted head for a cancelled member.
    """
    expansion = cast(Mapping[str, Any], unit.expansion or {})
    by_address: dict[Address, list[tuple[str, AcceptedHeadView]]] = defaultdict(list)
    if include_outputs:
        for (address, name), head in view.accepted_heads.items():
            by_address[address].append((name, head))
    result = []
    for member in expansion["members"]:
        addresses = member["units"]
        children = [view.units[a] for a in addresses]
        row: dict[str, Any] = {"key": member["key"], "status": "open"}
        if all(
            settled(u)
            and (
                not u.pending
                or (
                    fenced_cancellations
                    and u.status == "cancelled"
                    and u.reason in ("surplus", "deadline")
                )
            )
            for u in children
        ):
            failures = [u for u in children if u.status in {"rejected", "failed"}]
            cancelled = [u for u in children if u.status == "cancelled"]
            if failures:
                row.update(
                    status="failed",
                    reason="repair_exhausted"
                    if any(u.status == "rejected" for u in failures)
                    else "unit_failed",
                )
            elif cancelled:
                reason = cancelled[0].reason
                row.update(
                    status="timed_out" if reason == "deadline" else "cancelled", reason=reason
                )
            else:
                row.update(
                    status="accepted",
                    outputs={
                        name: {**asdict(head), "attempt": view.units[address].attempt}
                        for address in addresses
                        for name, head in by_address.get(address, ())
                    },
                )
        result.append(row)
    return result


def map_threshold(stage: GraphStage, rows: Sequence[Mapping[str, Any]]) -> tuple[bool, bool]:
    """Whether admission is closed and whether the currently terminal result is acceptable."""
    count = len(rows)
    accepted = sum(row["status"] == "accepted" for row in rows)
    opened = sum(row["status"] == "open" for row in rows)
    failed = sum(
        row["status"] in {"failed", "timed_out"}
        or (row["status"] == "cancelled" and row.get("reason") != "surplus")
        for row in rows
    )
    policy = stage.kind_fields.get("complete_when", "all")
    tolerance = stage.kind_fields.get("tolerate_failures", 0)
    limit = (
        (count * int(tolerance["percent"])) // 100
        if isinstance(tolerance, dict)
        else int(str(tolerance))
    )
    if policy == "all":
        return opened == 0, failed <= limit
    if isinstance(policy, dict) and "deadline" in policy:
        return opened == 0, failed <= limit and (count == 0 or accepted > 0)
    target = int(policy["quorum"]) if isinstance(policy, dict) else 1
    return accepted >= target or accepted + opened < target, accepted >= target and failed <= limit
