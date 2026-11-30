"""What one compile keeps from pass to pass (03, A1): the document, the stages with their addresses
and pointers, whole-ness per stage, output, binding and workflow input, the findings, and what each
pass gives the next. Pure; one value per call of the compiler.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from mission_control.domain.engine.compiler.canonical_json import Hash
from mission_control.domain.engine.compiler.compile_types import (
    Address,
    CatalogItem,
    CompileMode,
    CompileWorld,
    Edge,
    LayerValues,
    LockEntry,
    Need,
    ProviderTableSlice,
    ResolvedGraph,
    ResolvedOutputs,
    ResolvedStage,
    WorldRead,
)
from mission_control.domain.engine.compiler.contracts.contract_resolver import ContractResolver
from mission_control.domain.engine.compiler.findings import DraftFinding, FindingList, Findings
from mission_control.domain.engine.compiler.manifest_pointer import PathPart, pointer_of
from mission_control.domain.engine.compiler.manifest_types import (
    JsonPointer,
    Manifest,
    Placement,
    Ref,
    StageDecl,
)
from mission_control.domain.engine.compiler.registry.registries import (
    CompilerRegistries,
    RegistrationError,
)
from mission_control.domain.engine.expressions import CelProgram, ExpressionEvaluator

# Passes 1 to 9 mark what they refuse or leave open as not whole (A1).
MARKING_STEPS = range(1, 10)


class RegistryError(RegistrationError):
    """A registered check returned a code that is not in its own `codes` list: a defect, which
    reaches the caller as 01's INTERNAL_ERROR (7.3, invariant 6)."""


class LockBodyMissing(Exception):
    """In `locked` mode, a lock entry whose body the world does not hold: a defect (A2 step 2)."""


@dataclass
class PlannedStage:
    """One stage as the passes see it."""

    decl: StageDecl
    path: tuple[PathPart, ...]
    where: JsonPointer
    address: Address
    first: bool = True  # the first of the stages that share its key in its container
    whole: bool = True
    environment: LayerValues = field(default_factory=lambda: LayerValues({}))
    provider: Ref | None = None
    opens_session: bool = False
    outputs: ResolvedOutputs | None = None
    needs: Sequence[Need] = ()
    placements: Mapping[str, Sequence[Placement | None]] = field(default_factory=dict)
    programs: dict[JsonPointer, CelProgram] = field(default_factory=dict)


def order_of(
    document: Mapping[str, object], positions: Mapping[tuple[PathPart, ...], tuple[int, int]]
) -> Callable[[str], tuple[int, ...]]:
    """The manifest's order of a pointer: the line and column of the node it addresses, or of the
    nearest node above it; the whole document comes first."""
    by_pointer: dict[str, tuple[int, int]] = {}
    for path, position in positions.items():
        by_pointer.setdefault(pointer_of(document, path), position)

    def order(where: str) -> tuple[int, ...]:
        probe = where
        while True:
            if probe in by_pointer:
                line, column = by_pointer[probe]
                return (line, column, len(where))
            if probe == "":
                return (-1, -1, 0)
            probe = probe.rsplit("/", 1)[0]

    return order


@dataclass
class Compilation:
    registries: CompilerRegistries
    evaluator: ExpressionEvaluator
    resolver: ContractResolver
    world: CompileWorld | None
    mode: CompileMode
    document: dict[str, object]
    positions: Mapping[tuple[PathPart, ...], tuple[int, int]]
    document_hash: Hash
    host: ResolvedStage | None = None
    manifest: Manifest | None = None
    findings: Findings = field(default_factory=Findings)
    stages: list[PlannedStage] = field(default_factory=list)
    stages_at: tuple[PathPart, ...] = ()
    outputs_not_whole: set[tuple[int, str]] = field(default_factory=set)
    bindings_not_whole: set[tuple[int, str]] = field(default_factory=set)
    inputs_not_whole: set[str] = field(default_factory=set)
    # Pass 6
    edges: list[Edge] = field(default_factory=list)
    # Pass 7
    entries: dict[Ref, LockEntry] = field(default_factory=dict)
    items: dict[Ref, CatalogItem] = field(default_factory=dict)  # by the ref as written
    # Pass 8
    workflow_values: LayerValues = field(default_factory=lambda: LayerValues({}))
    # Pass 9
    inputs: ResolvedOutputs | None = None
    # Pass 11
    workflow_programs: dict[JsonPointer, CelProgram] = field(default_factory=dict)
    _marked: int = 0
    _order: Callable[[str], tuple[int, ...]] | None = None

    # --- findings -------------------------------------------------------------------------------

    def list_of(self, code: str) -> FindingList:
        entry = self.registries.code(code)
        if entry is None:
            raise RegistryError(f"the code {code} is not registered")
        return entry.list

    def add(self, draft: DraftFinding, *, step: int, subject: str = "") -> None:
        self.findings.add(draft, step=step, subject=subject, as_list=self.list_of(draft.code))

    def order(self, where: str) -> tuple[int, ...]:
        if self._order is None:
            self._order = order_of(self.document, self.positions)
        return self._order(where)

    # --- stages ---------------------------------------------------------------------------------

    def set_stages(self, decls: Sequence[StageDecl], at: tuple[PathPart, ...]) -> None:
        """The stages of the top container, each with its path, pointer and address."""
        self.stages_at = at
        node: Any = self.document
        for part in at:
            node = node.get(part) if isinstance(node, dict) else None
        entries = node if isinstance(node, list) else []
        positions = [i for i, entry in enumerate(entries) if isinstance(entry, dict)]
        prefix = f"{self.host.address}/" if self.host is not None else ""
        seen: set[str] = set()
        for decl, position in zip(decls, positions, strict=True):
            path = (*at, position)
            planned = PlannedStage(
                decl=decl,
                path=path,
                where=pointer_of(self.document, path),
                address=Address(prefix + decl.key),
                first=decl.key not in seen,
            )
            seen.add(decl.key)
            self.stages.append(planned)

    def first_stage(self, key: str) -> PlannedStage | None:
        for stage in self.stages:
            if stage.decl.key == key and stage.first:
                return stage
        return None

    def whole_stages(self) -> list[PlannedStage]:
        return [s for s in self.stages if s.whole and s.first]

    def index_of(self, stage: PlannedStage) -> int:
        return self.stages.index(stage)

    def output_whole(self, stage: PlannedStage, name: str) -> bool:
        return stage.whole and (self.index_of(stage), name) not in self.outputs_not_whole

    def binding_whole(self, stage: PlannedStage, name: str) -> bool:
        return stage.whole and (self.index_of(stage), name) not in self.bindings_not_whole

    def mark_from_findings(self) -> None:
        """Mark as not whole what a refusal or an open item of passes 1 to 9 is about (A1). A
        finding about a provider, a model or a transfer profile marks nothing."""
        items = self.findings.items
        for found in items[self._marked :]:
            if found.step not in MARKING_STEPS or found.list == "warning":
                continue
            self._mark(found.draft.where)
        self._marked = len(items)

    def _mark(self, where: str) -> None:
        if where.endswith(("/environment/provider", "/environment/model", "/transfer/profile")):
            return
        inputs_at = "/workflow/inputs/"
        if self.host is None and where.startswith(inputs_at):
            self.inputs_not_whole.add(where[len(inputs_at) :].split("/", 1)[0])
            return
        for index, stage in enumerate(self.stages):
            if where != stage.where and not where.startswith(stage.where + "/"):
                continue
            rest = where[len(stage.where) :].split("/")[1:]
            if len(rest) >= 2 and rest[0] == "outputs":
                self.outputs_not_whole.add((index, rest[1]))
            elif len(rest) >= 2 and rest[0] == "inputs":
                self.bindings_not_whole.add((index, rest[1]))
            else:
                stage.whole = False

    # --- what the later passes read -------------------------------------------------------------

    def world_or_empty(self) -> CompileWorld:
        if self.world is not None:
            return self.world
        from mission_control.domain.engine.compiler.compile_types import PrincipalId, TenantId

        return CompileWorld(
            tenant=TenantId(""),
            owner=PrincipalId(""),
            release="",
            catalog=None,
            lock=None,
            current=None,
            items={},
            asked=frozenset(),
            provider_table=ProviderTableSlice("", {}),
            lookups={},
            read_at=WorldRead("", "", ""),
        )

    def transfer_item(self, stage: PlannedStage | None) -> CatalogItem | None:
        values = stage.environment.values if stage is not None else self.workflow_values.values
        value = values.get("transfer.profile")
        if value is None:
            return None
        return self.items.get(Ref(str(value.value)))

    def inline_limit(self, stage: PlannedStage | None) -> int | None:
        item = self.transfer_item(stage)
        limit = item.body.get("inline_limit_bytes") if item is not None else None
        return limit if isinstance(limit, int) else None

    def resolved_stage(self, stage: PlannedStage) -> ResolvedStage:
        outputs = stage.outputs or ResolvedOutputs(stage.address, {}, ())
        return ResolvedStage(
            document=self.document_hash,
            address=stage.address,
            where=stage.where,
            decl=stage.decl,
            expanded_from=None,
            environment=stage.environment,
            opens_session=stage.opens_session,
            provider=stage.provider,
            needs=tuple(stage.needs),
            outputs=outputs,
            placements=dict(stage.placements),
            programs=dict(stage.programs),
            whole=stage.whole,
        )

    def resolved_graph(self) -> ResolvedGraph:
        from mission_control.domain.engine.compiler.canonical_json import hash_canonical
        from mission_control.domain.engine.compiler.compile_types import Lock

        lock = None
        if self.mode == "draft":
            entries = dict(sorted(self.entries.items()))
            lock = Lock(hash_canonical(entries), entries)
        return ResolvedGraph(
            document=self.document_hash,
            stages={s.address: self.resolved_stage(s) for s in self.stages if s.first},
            edges=tuple(self.edges),
            lock=lock,
            workflow=self.workflow_values,
            inputs=self.inputs or ResolvedOutputs(Address(""), {}, ()),
            programs=dict(self.workflow_programs),
        )
