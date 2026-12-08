"""Read a released map's selected collection and prepare one compare-and-commit expansion."""

import asyncio
import json
from collections.abc import Mapping
from dataclasses import asdict, replace
from typing import Any, Protocol, cast

from mission_control.application.engine.planned_graph import planned_expansion
from mission_control.domain.engine.canonical_json import Hash, hash_canonical, write_canonical
from mission_control.domain.engine.compiler.compile_types import Address, GraphIR
from mission_control.domain.engine.scheduler.activation import classify
from mission_control.domain.engine.scheduler.decisions import Admit, Decide, Expand
from mission_control.domain.engine.scheduler.instances import (
    graph_for_instances,
    instance_state,
    item_input,
)
from mission_control.domain.engine.scheduler.loop_carry import carried_inputs
from mission_control.domain.engine.scheduler.map_controller import (
    MapRefused,
    expand_map,
    validate_keys,
)
from mission_control.domain.engine.scheduler.state import AcceptedHeadView, RunState
from mission_control.domain.engine.sealed_plan import InputRef, PlanSource, seal_plan
from mission_control.domain.surface.edge_types import TenantId


class MapCustody(Protocol):
    async def get(self, tenant: TenantId, digest: str) -> bytes: ...
    async def put(self, tenant: TenantId, data: bytes, media_type: str) -> Hash: ...


def instance_inputs(inputs: Mapping[str, InputRef], state: RunState) -> dict[str, InputRef]:
    values = dict(inputs)
    values.update(carried_inputs(state))
    for unit in state.units.values():
        for key, source in cast(dict[str, Any], (unit.expansion or {}).get("inputs", {})).items():
            name = f"@host:{unit.address}:{key}"
            selected = PlanSource(**source)
            if selected.hash is not None and selected.size is not None:
                values[name] = InputRef(
                    name, selected.hash, selected.size, selected.media_type, selected
                )
        # The map stores its selected row on each direct member unit. A loop or
        # subgraph nested in that member still binds the nearest enclosing map.
        member = unit
        while member.item is None and member.parent in state.units:
            member = state.units[member.parent]
        if item := member.item:
            name = item_input(unit.address)
            values[name] = InputRef(
                name, Hash(str(item["hash"])), int(str(item["size"])), "application/json"
            )
    return values


async def prepare_expansions(
    tenant: TenantId,
    graph: GraphIR,
    state: RunState,
    custody: MapCustody,
    width: int,
    inputs: Mapping[str, InputRef],
) -> dict[Address, Expand | Decide]:
    pending: dict[Address, Expand | Decide] = {}
    limit = asyncio.Semaphore(12)

    async def store_row(row: dict[str, Any]) -> dict[str, Any]:
        data = write_canonical(row)
        async with limit:
            digest = await custody.put(tenant, data, "application/json")
        return {"key": row["key"], "hash": digest, "size": len(data)}

    for address, unit in state.units.items():
        if (
            unit.kind not in {"map", "subgraph"}
            or unit.scope != state.prefix
            or unit.expansion is not None
            or unit.status != "ready"
        ):
            continue
        stage = graph.stages[unit.stage]
        if unit.kind == "subgraph":
            concrete = graph_for_instances(graph, state.units)
            current = instance_state(state)
            host = concrete.stages[address]
            incoming = classify(host, concrete, current.units, state.edge_outcomes)
            sources = seal_plan(
                host,
                Admit(address, unit.attempt + 1, 1, "compute"),
                incoming,
                state.accepted_heads,
                inputs,
                check_input_presence=True,
                source_attempts={a: u.attempt for a, u in state.units.items()},
            )
            bindings = {e.binding: asdict(e.sources[0]) for e in sources.entries if e.sources}
            if "graph_from" in stage.kind_fields:
                pending[address] = await planned_expansion(
                    tenant, graph, state, unit, custody, bindings
                )
                continue
            expanded = expand_map(graph, unit, [{"key": "body"}], {}, width)
            from mission_control.domain.engine.scheduler.decisions import NewUnit

            children = tuple(
                NewUnit(
                    Address(address + child[len(unit.stage) :]),
                    child,
                    graph.stages[child].kind,
                    address,
                )
                for child in stage.children
            )
            pending[address] = replace(
                expanded,
                units=children,
                expansion={
                    "kind": "subgraph",
                    "inputs": bindings,
                    "product_hash": graph.hash,
                    "members": [
                        {
                            "key": "body",
                            "prefix": address,
                            "units": [child.address for child in children],
                        }
                    ],
                },
            )
            continue
        over = stage.kind_fields["over"]
        amendment = next(
            (
                command
                for command in reversed(state.commands)
                if command.get("kind") == "limit_extended" and command.get("address") == address
            ),
            None,
        )
        selected = amendment.get("source") if amendment else None
        if amendment:
            stage = replace(
                stage, kind_fields={**stage.kind_fields, "max_items": amendment["limit"]}
            )
        if isinstance(over, str):
            ref: InputRef | AcceptedHeadView
            producer, _, output = over.partition(".")
            if producer == "inputs":
                ref = inputs[output]
            else:
                prefix = address.rpartition("/")[0]
                producer_address = Address(f"{prefix}/{producer}" if prefix else producer)
                ref = state.accepted_heads[producer_address, output]
            source = selected if isinstance(selected, dict) else asdict(ref)
            rows = json.loads(await custody.get(tenant, str(source["hash"])))
        else:
            rows = over
            source = {"inline_hash": hash_canonical(over)}
            if selected is not None and selected != source:
                raise ValueError("Amended map source differs from the original held input")
        try:
            checked = validate_keys(rows, stage, address)
        except MapRefused as error:
            pending[address] = Decide(
                address,
                unit.attempt,
                "wait",
                "rejected",
                True,
                "person",
                str(error),
                "wait",
                None,
                None,
                (),
                {},
                None,
                None,
                witness={"cause": str(error), "source": source},
            )
            continue
        refs = await asyncio.gather(*(store_row(row) for row in checked))
        expanded = expand_map(graph, unit, refs, source, width)
        if len(refs) > 1 and stage.kind_fields.get("stagger") and unit.configuration_hash:
            sealed = json.loads(await custody.get(tenant, unit.configuration_hash))
            if stamp := sealed.get("stagger"):
                expanded = replace(expanded, expansion={**expanded.expansion, "stagger": stamp})
        pending[address] = expanded
    return pending
