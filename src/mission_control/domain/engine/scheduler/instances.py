"""Resolve sealed stage definitions against a single concrete activation tree."""

from collections.abc import Mapping
from dataclasses import replace

from mission_control.domain.engine.compiler.compile_types import Address, GraphIR, GraphStage
from mission_control.domain.engine.scheduler.state import RunState, UnitView


def item_input(address: Address) -> str:
    return f"@item:{address}"


def _relative(unit: UnitView, definition: str) -> Address:
    """Replace the shared definition prefix with its actual instance prefix."""
    source = unit.stage.split("/")
    target = definition.split("/")
    concrete = unit.address.split("/")
    index = 0
    for local, segment in zip(source, target, strict=False):
        if local != segment:
            break
        index = concrete.index(local, index) + 1
    common = 0
    while common < min(len(source), len(target)) and source[common] == target[common]:
        common += 1
    # Lateral references share the member/round; a reference to the container ends there.
    while (
        common < len(target)
        and index < len(concrete)
        and concrete[index].startswith(("item:", "iter:"))
    ):
        index += 1
    return Address("/".join(concrete[:index] + target[common:]))


def _source(graph: GraphIR, unit: UnitView, source: str) -> str:
    if source in {"navigation", "records"}:
        return f"inputs.@{source}:{unit.stage}"
    if source == "item":
        return "inputs." + item_input(unit.address)
    if source.startswith("carry."):
        # An input name unreachable in authored workflow inputs. The planner supplies it
        # only for a previous completed round, with the revision selected at that cutoff.
        return f"inputs.@carry:{unit.address}:{source.removeprefix('carry.')}"
    if source.startswith("inputs."):
        parent = unit.stage.rpartition("/")[0]
        while parent:
            host = graph.stages.get(Address(parent))
            if host and host.kind == "subgraph":
                return f"inputs.@host:{_relative(unit, parent)}:{source.removeprefix('inputs.')}"
            parent = parent.rpartition("/")[0]
        return source
    key, dot, output = source.partition(".")
    if not dot:
        return source
    if "/" not in unit.address and "." not in output:
        return source
    prefix = unit.stage.rpartition("/")[0]
    while True:
        candidate = Address(f"{prefix}/{key}" if prefix else key)
        if candidate in graph.stages:
            return f"/{_relative(unit, candidate)}.{output}"
        if not prefix:
            return source
        prefix = prefix.rpartition("/")[0]


def graph_for_instances(graph: GraphIR, units: Mapping[Address, UnitView]) -> GraphIR:
    stages: dict[Address, GraphStage] = {}
    for address, unit in units.items():
        definition = graph.stages[unit.stage]
        bindings = tuple(
            replace(b, sources=tuple(_source(graph, unit, s) for s in b.sources))
            for b in definition.bindings
        )
        incoming = tuple(
            replace(edge, source=_relative(unit, edge.source), target=address)
            for edge in definition.incoming
        )
        routes = tuple(
            replace(
                route,
                branches=tuple(
                    (program, tuple(_relative(unit, t) for t in targets))
                    for program, targets in route.branches
                ),
                otherwise=tuple(_relative(unit, t) for t in route.otherwise),
            )
            for route in definition.routes
        )
        # A map member has one repair before its rejection becomes a terminal gap.
        in_member = any(segment.startswith("item:") for segment in address.split("/"))
        stages[address] = replace(
            definition,
            address=address,
            incoming=incoming,
            bindings=bindings,
            routes=routes,
            on_reject="fail"
            if in_member and definition.on_reject is None
            else definition.on_reject,
        )
    rank = {definition: index for index, definition in enumerate(graph.order)}
    order = tuple(sorted(units, key=lambda address: (rank[units[address].stage], address)))
    return replace(graph, stages=stages, order=order)


def instance_state(state: RunState) -> RunState:
    return replace(state, units={a: replace(u, stage=a) for a, u in state.units.items()})
