"""Bind table operations without requiring their synthetic specs to pass domain checks."""

from collections.abc import Iterable, Mapping
from dataclasses import replace
from types import MappingProxyType
from typing import Any

from mission_control.domain.surface.constraints import constraints_of
from mission_control.domain.surface.edge_types import CodeFacts, Handler, ToolGroup
from mission_control.domain.surface.materialize import (
    BoundOperation,
    Operations,
    edge_refusals,
)
from mission_control.domain.surface.operation_registry import OperationRegistry
from mission_control.domain.surface.operation_spec import Domain, OperationSpec

# One table operation: its spec, the owner and MCP group its domain would give it, its handler.
TableBinding = tuple[OperationSpec, str, ToolGroup | None, Handler]


def table_spec(
    name: str,
    *,
    mode: Any,
    request: type,
    reply: type,
    principals: frozenset[Any],
    surfaces: frozenset[Any],
    person_only: bool = False,
    document_field: str | None = None,
    summary: str = "",
    features: tuple[str, ...] = ("mc.observe-explain",),
) -> OperationSpec:
    """A spec for a table case: only the facts the registry and the dispatcher read."""
    return OperationSpec(
        name=name,
        title=name,
        mode=mode,
        request=request,
        reply=reply,
        callers=principals,
        person_only=person_only,
        surfaces=surfaces,
        document_field=document_field,
        summary=summary or f"The table's {name}.",
        effect="reads" if mode == "read" else "writes",
        features=features,
    )


def bind_table_operations(
    bindings: Iterable[TableBinding],
    release: str,
    codes: Iterable[CodeFacts],
    extras: Mapping[str, Mapping[str, Any]] | None = None,
) -> Operations:
    """Build dispatch bindings and the corresponding published facts for table cases.

    `extras` gives more spec fields by operation name (`constraints`, `needs`, `refuses`).
    """
    registry = OperationRegistry()
    declarations = {}
    for given, owner, group, handler in bindings:
        spec = replace(given, **(extras or {}).get(given.name, {}))
        domain = Domain(
            name="table",
            title=owner,
            question="What does the table case exercise?",
            specs=(spec,),
            handlers=object,
        )
        registry.register(spec, owner=owner, group=group)
        declarations[spec.name] = (spec, domain, handler)

    snapshot = registry.snapshot(release, codes)
    return Operations(
        by_name={
            name: BoundOperation(
                spec=spec,
                domain=domain,
                facts=snapshot.entries[name],
                handler=handler,
                refuses=(*spec.refuses, *edge_refusals(spec)),
                own_refuses=spec.refuses,
                constraints=MappingProxyType(constraints_of(spec.request, spec.constraints)),
            )
            for name, (spec, domain, handler) in declarations.items()
        },
        snapshot=snapshot,
    )
