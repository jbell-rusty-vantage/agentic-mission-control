"""Compile a custody-held fragment against the host and catalog pinned at launch."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import asdict, replace
from typing import TYPE_CHECKING, Any, cast

from mission_control.domain.agents.agent_configuration import (
    build_agent_config,
    encode_agent_config,
)
from mission_control.domain.engine.canonical_json import (
    decode_value,
    encode_value,
    hash_bytes,
    write_canonical,
)
from mission_control.domain.engine.compiler import release_registries
from mission_control.domain.engine.compiler.compile_types import (
    Address,
    CompileResult,
    CompileWorld,
    GraphIR,
    ResolvedOutputContract,
    ResolvedStage,
)
from mission_control.domain.engine.compiler.compiler import Compiler
from mission_control.domain.engine.compiler.manifest_types import Ref
from mission_control.domain.engine.expressions import CelExpressionEvaluator
from mission_control.domain.engine.scheduler.decisions import Decide, Expand, NewUnit
from mission_control.domain.engine.scheduler.state import RunState, UnitView
from mission_control.domain.surface.edge_types import TenantId

if TYPE_CHECKING:
    from mission_control.application.engine.map_expansion import MapCustody


async def hydrated_graph(
    graph: GraphIR, state: RunState, custody: MapCustody, tenant: TenantId
) -> GraphIR:
    """The sealed graph with every installed fragment's stages added.

    The declared order is kept, because a binding ceiling admits by it (05 R-05-33, SD-118);
    `graph.stages` decodes in address order and must not replace it. Each fragment's own order
    follows, by its host's declared position, then address (a nested host comes after its parent).
    """
    stages = dict(graph.stages)
    declared = {address: index for index, address in enumerate(graph.order)}
    hosts = sorted(
        state.units.values(), key=lambda u: (declared.get(u.stage, len(declared)), u.address)
    )
    added: list[Address] = []
    for u in hosts:
        blob = (u.expansion or {}).get("installed_product")
        if not isinstance(blob, str):
            continue
        raw = await custody.get(tenant, blob)
        if hash_bytes(raw) != blob:
            raise ValueError("installed fragment digest mismatch")
        fragment = cast(GraphIR, decode_value(GraphIR, json.loads(raw)))
        if fragment.hash != (u.expansion or {}).get("product_hash"):
            raise ValueError("installed fragment identity changed")
        if u.expansion and "contracts" in u.expansion:
            actual = cast(
                tuple[ResolvedOutputContract, ...],
                decode_value(tuple[ResolvedOutputContract, ...], u.expansion["contracts"]),
            )
            stages[u.stage] = replace(stages[u.stage], outputs=actual)
        # Fragment stage addresses are rooted at the concrete host when compiled.
        for address in fragment.order:
            if address in stages:
                raise ValueError("installed fragment collides with an existing definition")
            stages[address] = fragment.stages[address]
            added.append(address)
    return replace(graph, stages=stages, order=(*graph.order, *added))


def compile_candidate(
    data: bytes, config: Mapping[str, Any], address: Address
) -> tuple[CompileResult, CompileWorld]:
    host = cast(ResolvedStage, decode_value(ResolvedStage, config["host"]))
    host = replace(host, address=address)
    world = cast(CompileWorld, decode_value(CompileWorld, config["world"]))
    compiler = Compiler(release_registries(), CelExpressionEvaluator())
    return compiler.compile_fragment(data, host, world), world


async def planned_expansion(
    tenant: TenantId,
    graph: GraphIR,
    state: RunState,
    unit: UnitView,
    custody: MapCustody,
    bindings: Mapping[str, object],
) -> Expand | Decide:
    definition = graph.stages[unit.stage]
    assert unit.configuration_hash
    config = json.loads(await custody.get(tenant, unit.configuration_hash))
    if config["parent_hash"] != graph.hash:
        raise ValueError("planner host changed since sealing")
    key, _, name = str(definition.kind_fields["graph_from"]).partition(".")
    prefix = unit.address.rpartition("/")[0]
    producer = Address(f"{prefix}/{key}" if prefix else key)
    head = state.accepted_heads[producer, name]
    document = await custody.get(tenant, head.hash)
    result, world = compile_candidate(document, config, unit.address)
    observed = {
        "fragment": asdict(head),
        "parent_hash": graph.hash,
        "lock_hash": world.lock.hash if world.lock else None,
    }

    def refusal(errors: object) -> Decide:
        return Decide(
            unit.address,
            unit.attempt,
            "wait",
            "rejected",
            True,
            "person",
            "fragment_refused",
            "wait",
            None,
            None,
            (),
            {},
            None,
            None,
            witness={**observed, "diagnostics": errors},
        )

    if not result.graph or result.refusals or result.open_items:
        return refusal(encode_value((*result.refusals, *result.open_items)))
    child_graph = result.graph
    outputs = {}
    for export in cast(list[dict[str, str]], definition.kind_fields["exports"]):
        key, _, name = export["from"].partition(".")
        child = child_graph.stages.get(Address(f"{unit.address}/{key}"))
        contract = (
            next((o for o in child.outputs if o.name == name and not o.standard), None)
            if child
            else None
        )
        if not contract:
            return refusal(
                [{"code": "OUTPUT_UNKNOWN", "where": "/exports", "source": export["from"]}]
            )
        outputs[export["output"]] = encode_value(replace(contract, name=export["output"]))
    assert world.lock
    items = {Ref(item.ref): item for item in world.items.values()}
    configs = {}
    for address in child_graph.order:
        stage = child_graph.stages[address]
        if stage.kind != "agent":
            return refusal([{"code": "KIND_NOT_BUILT", "where": stage.address, "kind": stage.kind}])
        data = encode_agent_config(build_agent_config(stage, world.lock, items))
        configs[address] = await custody.put(tenant, data, "application/json")
    blob = await custody.put(tenant, write_canonical(encode_value(child_graph)), "application/json")
    children = tuple(
        NewUnit(
            a,
            a,
            child_graph.stages[a].kind,
            unit.address,
            scope=unit.scope,
            product_hash=child_graph.hash,
            configuration_hash=configs[a],
        )
        for a in child_graph.order
        if a.rpartition("/")[0] == unit.address
    )
    return Expand(
        unit.address,
        children,
        (),
        expansion={
            **observed,
            "kind": "subgraph",
            "installed_product": blob,
            "product_hash": child_graph.hash,
            "inputs": dict(bindings),
            "contracts": list(outputs.values()),
            "members": [
                {"key": "body", "prefix": unit.address, "units": [c.address for c in children]}
            ],
        },
    )
