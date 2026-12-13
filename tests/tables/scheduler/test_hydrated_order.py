"""Defect: hydrating installed fragments replaces the declared stage order with address order.
05 R-05-33/34/39/41, SD-115, SD-118: a binding ceiling admits by the declared order, so the graph
a scheduler@3 tick sees must keep it, with fragment stages after it in a stable order.
"""

from __future__ import annotations

import json
from dataclasses import replace
from uuid import UUID

from tests.tables.scheduler.test_scheduler_table import HERE, _inputs, _reply, _state, load_graph

from mission_control.application.engine.planned_graph import hydrated_graph
from mission_control.domain.engine.canonical_json import (
    encode_value,
    hash_bytes,
    write_canonical,
)
from mission_control.domain.engine.compiler.compile_types import Address
from mission_control.domain.engine.expressions import CelExpressionEvaluator
from mission_control.domain.engine.scheduler.instances import graph_for_instances
from mission_control.domain.engine.scheduler.scheduler import Scheduler
from mission_control.domain.surface.edge_types import TenantId

TENANT = TenantId(UUID(int=1))


class Custody:
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}

    async def get(self, tenant: TenantId, digest: str) -> bytes:
        return self.blobs[digest]

    async def put(self, tenant: TenantId, data: bytes, media_type: str) -> str:
        digest = hash_bytes(data)
        self.blobs[digest] = data
        return digest


def _declared_order_case(scheduler: str) -> dict:
    case = json.loads((HERE / "cases/slots/declared_order.json").read_bytes())
    case["inputs"]["sealed"]["scheduler"] = scheduler
    return case


async def test_declared_order_survives_hydration_without_fragments() -> None:
    case = _declared_order_case("scheduler@3")
    graph = load_graph(case["graph"])
    state = _state(case["state"])
    # The decoded stages mapping is in address order; the declared order is z, then a.
    assert (tuple(graph.stages), tuple(graph.order)) == (("a", "z"), ("z", "a"))

    hydrated = await hydrated_graph(graph, state, Custody(), TENANT)

    assert tuple(hydrated.order) == ("z", "a")
    step = Scheduler(CelExpressionEvaluator()).step(
        graph_for_instances(hydrated, state.units), state, _inputs(case["inputs"])
    )
    # z is admitted and a waits on the declared cap, as under scheduler@1.
    assert _reply(step) == write_canonical(case["expected"])


async def test_fragment_stages_follow_the_declared_order_by_host() -> None:
    case = _declared_order_case("scheduler@3")
    graph = load_graph(case["graph"])
    custody = Custody()
    units = case["state"]["units"]
    template = graph.stages[Address("a")]
    # Each host installs a fragment whose own order is not its address order.
    for host, members in (("a", ("y", "c")), ("z", ("q", "b"))):
        addresses = tuple(Address(f"{host}/{m}") for m in members)
        fragment = replace(
            graph,
            stages={a: replace(template, address=a) for a in sorted(addresses)},
            order=addresses,
            hash=f"sha256:{host * 64}",
        )
        blob = await custody.put(
            TENANT, write_canonical(encode_value(fragment)), "application/json"
        )
        units[host]["expansion"] = {"installed_product": blob, "product_hash": fragment.hash}
    # Load the hosts in address order, as a reader might, to show the result does not depend on it.
    case["state"]["units"] = dict(sorted(units.items()))
    state = _state(case["state"])

    first = await hydrated_graph(graph, state, custody, TENANT)
    again = await hydrated_graph(
        graph, replace(state, units=dict(reversed(state.units.items()))), custody, TENANT
    )

    expected = ("z", "a", "z/q", "z/b", "a/y", "a/c")
    assert tuple(first.order) == expected
    assert tuple(again.order) == expected
    assert set(first.stages) == set(expected)
