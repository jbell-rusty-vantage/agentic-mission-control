"""Bind table operations without requiring their synthetic specs to pass domain checks."""

from collections.abc import Iterable, Mapping
from types import MappingProxyType
from typing import Any

from mission_control.domain.surface.constraints import constraints_of
from mission_control.domain.surface.edge_types import CodeFacts, Handler, OperationEntry
from mission_control.domain.surface.materialize import (
    BoundOperation,
    Operations,
    edge_refusals,
    to_entry,
)
from mission_control.domain.surface.operation_registry import OperationRegistry
from mission_control.domain.surface.operation_spec import Domain, OperationSpec, TodayFacts


def bind_table_operations(
    bindings: Iterable[tuple[OperationEntry, Handler]],
    release: str,
    codes: Iterable[CodeFacts],
    extras: Mapping[str, Mapping[str, Any]] | None = None,
) -> Operations:
    """Build dispatch bindings and the corresponding published facts for table cases.

    `extras` gives more spec fields by operation name (`constraints`, `needs`, `refuses`).
    """
    registry = OperationRegistry()
    declarations = {}
    for entry, handler in bindings:
        spec = OperationSpec(
            name=entry.name,
            title=entry.name,
            mode=entry.mode,
            request=entry.request,
            reply=entry.reply,
            callers=entry.principals,
            person_only=entry.person_only,
            surfaces=entry.surfaces,
            document_field=entry.document_field,
            summary=entry.summary,
            effect="reads" if entry.mode == "read" else "writes",
            features=entry.features,
            local=entry.local,
            today_facts=TodayFacts(owner=entry.owner, group=entry.group, summary=entry.summary),
            **(extras or {}).get(entry.name, {}),
        )
        domain = Domain(
            name="table",
            title="Table operations",
            question="What does the table case exercise?",
            specs=(spec,),
            handlers=object,
        )
        registry.register(to_entry(spec, domain))
        declarations[entry.name] = (spec, domain, handler)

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
