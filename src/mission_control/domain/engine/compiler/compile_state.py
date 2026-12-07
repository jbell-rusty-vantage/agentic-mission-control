"""What one compile keeps from pass to pass (03, A1): the document, the stages with their addresses,
pointers and containers, whole-ness per stage, output, binding and workflow input, the findings,
and what each pass gives the next. Pure; one value per call of the compiler.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from mission_control.domain.engine.canonical_json import Hash, hash_canonical
from mission_control.domain.engine.compiler.accepted_names import read_stage_transfer_profile
from mission_control.domain.engine.compiler.compile_types import (
    Address,
    CatalogItem,
    CompileMode,
    CompileWorld,
    Edge,
    LayerValues,
    Lock,
    LockEntry,
    Need,
    PrincipalId,
    ProviderTableSlice,
    ResolvedGraph,
    ResolvedOutputs,
    ResolvedStage,
    TenantId,
    TransferProfile,
    WorldRead,
)
from mission_control.domain.engine.compiler.contracts.contract_resolver import ContractResolver
from mission_control.domain.engine.compiler.findings import DraftFinding, Findings
from mission_control.domain.engine.compiler.manifest_parse import to_stages
from mission_control.domain.engine.compiler.manifest_pointer import (
    PathPart,
    make_pointer,
    split,
    walk_path,
)
from mission_control.domain.engine.compiler.manifest_types import (
    JsonPointer,
    Manifest,
    Placement,
    Ref,
    StageDecl,
)
from mission_control.domain.engine.compiler.registry.compiler_registries import CompilerRegistries
from mission_control.domain.engine.expressions import CelProgram, ExpressionEvaluator

TOP = Address("")  # the top container
# Passes 1 to 9 mark what they refuse or leave open as not whole (A1).
MARKING_STEPS = range(1, 10)
# The kinds whose bodies see only their own declared inputs (03, 5.6, the scope rule).
CLOSED_BODIES = ("subgraph", "call")


class LockBodyMissing(Exception):
    """In `locked` mode, a lock entry whose body the world does not hold, or holds with another
    hash: a defect (A2 step 2; A9)."""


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
    container: Address = TOP  # the address of the container whose body holds it
    expanded_from: JsonPointer | None = None  # the entry an expanded stage came from


def make_order(
    document: Mapping[str, object], positions: Mapping[tuple[PathPart, ...], tuple[int, int]]
) -> Callable[[str], tuple[int, ...]]:
    """The manifest's order of a pointer: the line and column of the node it addresses, or of the
    nearest node above it; the whole document comes first."""
    by_pointer: dict[str, tuple[int, int]] = {}
    for path, position in positions.items():
        by_pointer.setdefault(make_pointer(document, path), position)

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


def make_empty_world() -> CompileWorld:
    """The world of `validate`, which has none: nothing in it."""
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


@dataclass
class Compilation:
    registries: CompilerRegistries
    evaluator: ExpressionEvaluator
    resolver: ContractResolver
    world: CompileWorld | None  # None: `validate`
    mode: CompileMode
    document: dict[str, object]
    positions: Mapping[tuple[PathPart, ...], tuple[int, int]]
    document_hash: Hash
    host: ResolvedStage | None = None
    manifest: Manifest | None = None
    findings: Findings = field(default_factory=Findings)
    stages: list[PlannedStage] = field(default_factory=list)
    stages_at: tuple[PathPart, ...] = ()
    # Whole-ness of an output and of a binding, by the stage's address and the name (A1).
    outputs_not_whole: set[tuple[str, str]] = field(default_factory=set)
    bindings_not_whole: set[tuple[str, str]] = field(default_factory=set)
    inputs_not_whole: set[str] = field(default_factory=set)
    not_checked: list[str] = field(default_factory=list)  # `validate`: what needs a world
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

    def add(self, draft: DraftFinding, *, step: int, subject: str = "") -> None:
        as_list = self.registries.list_of(draft.code)
        self.findings.add(draft, step=step, subject=subject, as_list=as_list)

    def order(self, where: str) -> tuple[int, ...]:
        if self._order is None:
            self._order = make_order(self.document, self.positions)
        return self._order(where)

    # --- stages ---------------------------------------------------------------------------------

    def set_stages(self, decls: Sequence[StageDecl], at: tuple[PathPart, ...]) -> None:
        """The stages of the top container, and of every container's body as its kind's fragment
        names it (7.4, invariant 12), each with its path, pointer and address, the container
        before its body."""
        self.stages_at = at
        prefix = self.host.address if self.host is not None else ""
        self._add_stages(decls, at, Address(""), prefix)

    def _add_stages(
        self, decls: Sequence[StageDecl], at: tuple[PathPart, ...], container: Address, prefix: str
    ) -> None:
        node = walk_path(self.document, at)
        entries = node if isinstance(node, list) else []
        positions = [i for i, entry in enumerate(entries) if isinstance(entry, dict)]
        seen: set[str] = set()
        for decl, position in zip(decls, positions, strict=True):
            path = (*at, position)
            planned = PlannedStage(
                decl=decl,
                path=path,
                where=make_pointer(self.document, path),
                address=Address(f"{prefix}/{decl.key}" if prefix else decl.key),
                first=decl.key not in seen,
                container=container,
            )
            seen.add(decl.key)
            self.stages.append(planned)
            fragment = self.registries.fragment(decl.kind)
            body = fragment.body if fragment is not None else None
            if body and isinstance(decl.kind_fields.get(body), list):
                inner = to_stages(decl.kind_fields[body])
                self._add_stages(inner, (*path, body), planned.address, planned.address)

    def add_expanded(
        self, decls: Sequence[StageDecl], entry: JsonPointer, container: Address
    ) -> None:
        """Stages a fragment's `expand` returned for one entry, joining the entry's container
        (7.4, invariant 6). A finding about one points at the entry it came from."""
        taken = {s.decl.key for s in self.stages if s.container == container}
        for decl in decls:
            self.stages.append(
                PlannedStage(
                    decl=decl,
                    path=(),
                    where=entry,
                    address=Address(f"{container}/{decl.key}" if container else decl.key),
                    first=decl.key not in taken,
                    container=container,
                    expanded_from=entry,
                )
            )
            taken.add(decl.key)

    def find_stage_by_address(self, address: str) -> PlannedStage | None:
        for stage in self.stages:
            if stage.address == address and stage.first:
                return stage
        return None

    def visible_containers(self, stage: PlannedStage) -> list[Address]:
        """The containers whose stages `stage` may name under the scope rule: its own, then each
        enclosing one, stopping at the body of a `subgraph` or a `call`, which sees only its own
        declared inputs."""
        out = [stage.container]
        for holder in self.list_holders(stage):
            if holder.decl.kind in CLOSED_BODIES:
                break
            out.append(holder.container)
        return out

    def find_stage(
        self, key: str, consumer: PlannedStage | None
    ) -> tuple[PlannedStage | None, bool]:
        """The stage a key names from `consumer`, and whether the scope rule allows it: the first
        of that key in the nearest container it may name, else the first anywhere, out of scope."""
        if consumer is not None:
            for container in self.visible_containers(consumer):
                for stage in self.stages:
                    if stage.container == container and stage.decl.key == key and stage.first:
                        return stage, True
        for stage in self.stages:
            if stage.decl.key == key and stage.first:
                return stage, consumer is None
        return None, False

    def list_holders(self, stage: PlannedStage) -> list[PlannedStage]:
        """The containers that enclose the stage, the nearest first: the one walk up."""
        holders: list[PlannedStage] = []
        current = stage.container
        while current:
            holder = self.find_stage_by_address(current)
            if holder is None:
                break
            holders.append(holder)
            current = holder.container
        return holders

    def enclosing(self, stage: PlannedStage, *kinds: str) -> PlannedStage | None:
        """The nearest container of one of the kinds that encloses the stage."""
        return next((h for h in self.list_holders(stage) if h.decl.kind in kinds), None)

    def find_first_stage(self, key: str) -> PlannedStage | None:
        return self.find_stage(key, None)[0]

    def list_whole_stages(self) -> list[PlannedStage]:
        return [s for s in self.stages if s.whole and s.first]

    def find_index(self, stage: PlannedStage) -> int:
        return self.stages.index(stage)

    # Whole-ness is read through these four only (A1: a pass reads what the passes before it
    # left whole).

    def input_whole(self, name: str) -> bool:
        return name not in self.inputs_not_whole

    def output_whole(self, stage: PlannedStage, name: str) -> bool:
        return stage.whole and (stage.address, name) not in self.outputs_not_whole

    def binding_whole(self, stage: PlannedStage, name: str) -> bool:
        return stage.whole and (stage.address, name) not in self.bindings_not_whole

    def list_outputs_not_whole(self, stage: PlannedStage) -> frozenset[str]:
        """The names of the stage's outputs a finding marked not whole."""
        return frozenset(name for at, name in self.outputs_not_whole if at == stage.address)

    def mark_from_findings(self) -> None:
        """Mark as not whole what a refusal or an open item of passes 1 to 9 is about (A1). A
        finding about a provider, a model or a transfer profile marks nothing."""
        items = self.findings.items
        for found in items[self._marked :]:
            if found.step not in MARKING_STEPS or found.list == "warning":
                continue
            self._mark(found.draft)
        self._marked = len(items)

    def _mark(self, draft: DraftFinding) -> None:
        """Mark what one finding is about, its pointer read as tokens (7.3, R-H): a workflow
        input, an output, a binding, or else the deepest stage the pointer is inside. A
        `KEY_DUPLICATE` on a stage's bindings or outputs points at their list and marks only the
        entries that share the name, which pass 4 marked itself (A1, "Whole-ness")."""
        tokens = split(draft.where)
        if tokens[-2:] in (["environment", "provider"], ["environment", "model"]):
            return  # a finding about a provider, a model or a transfer profile marks no stage
        if tokens[-2:] == ["transfer", "profile"]:
            return
        if self.host is None and tokens[:2] == ["workflow", "inputs"] and len(tokens) > 2:
            self.inputs_not_whole.add(tokens[2])
            return
        for stage in self.stages:  # an expanded stage: the pointer of its entry
            if stage.expanded_from is not None and tokens == split(stage.where):
                stage.whole = False
        best: tuple[PlannedStage, list[str]] | None = None
        for stage in self.stages:
            own = split(stage.where)
            if stage.expanded_from is not None or tokens[: len(own)] != own:
                continue
            if best is None or len(own) > len(best[1]):
                best = (stage, own)
        if best is None:
            return
        stage, own = best
        rest = tokens[len(own) :]
        if rest[:1] in (["outputs"], ["inputs"]) and len(rest) == 1:
            if draft.code == "KEY_DUPLICATE" and draft.reason in ("binding", "output"):
                return
        if len(rest) >= 2 and rest[0] == "outputs":
            self.outputs_not_whole.add((stage.address, rest[1]))
        elif len(rest) >= 2 and rest[0] == "inputs":
            self.bindings_not_whole.add((stage.address, rest[1]))
        else:
            stage.whole = False

    # --- what the later passes read -------------------------------------------------------------

    def read_world(self) -> CompileWorld:
        return self.world if self.world is not None else make_empty_world()

    def transfer_profile(self, stage: PlannedStage | None) -> TransferProfile | None:
        """The stage's (or with none, the workflow's) transfer profile, read as `fit` reads it."""
        values = stage.environment if stage is not None else self.workflow_values
        return read_stage_transfer_profile(values, self.world)

    def inline_limit(self, stage: PlannedStage | None) -> int | None:
        profile = self.transfer_profile(stage)
        return None if profile is None else profile.inline_limit_bytes

    def resolved_stage(self, stage: PlannedStage) -> ResolvedStage:
        outputs = stage.outputs or ResolvedOutputs(stage.address, {}, ())
        return ResolvedStage(
            document=self.document_hash,
            address=stage.address,
            where=stage.where,
            decl=stage.decl,
            expanded_from=stage.expanded_from,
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
            workflow_fields=self.manifest.workflow.owned if self.manifest else {},
            inputs=self.inputs or ResolvedOutputs(Address(""), {}, ()),
            programs=dict(self.workflow_programs),
        )
