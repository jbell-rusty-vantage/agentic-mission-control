"""The two interfaces through which another specification adds to compile (03, 7.4): the registered
check and the schema fragment, with the settings and profile-layer keys a fragment declares.

`StaticFragment` is a schema fragment written as data, for an owner whose fragment needs no code of
its own (03's `AGENT_FRAGMENT` at build step 2, and a test's fragment).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal, Protocol

if TYPE_CHECKING:
    from mission_control.domain.engine.compiler.compile_types import (
        CatalogItem,
        CompileWorld,
        FragmentExpression,
        FragmentReference,
        Layer,
        ProviderCells,
        ResolvedGraph,
        ResolvedOutputContract,
        ResolvedStage,
    )
    from mission_control.domain.engine.compiler.findings import DraftFinding
    from mission_control.domain.engine.compiler.manifest_types import JsonPointer, StageDecl
    from mission_control.domain.engine.expressions import FactType

SettingRule = Literal["single", "list", "authority"]


class RegisteredCheck(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def owner(self) -> str: ...

    @property
    def phase(self) -> Literal["compile", "cells", "forecast"]: ...

    @property
    def codes(self) -> Sequence[str]: ...

    def lookup_keys(self, document: Mapping[str, object], world: CompileWorld) -> Sequence[str]: ...


class CompileCheck(RegisteredCheck, Protocol):
    def run(self, graph: ResolvedGraph, world: CompileWorld) -> Sequence[DraftFinding]: ...


class CellsCheck(RegisteredCheck, Protocol):
    def run(
        self, stage: ResolvedStage, cells: ProviderCells, where: JsonPointer, world: CompileWorld
    ) -> Sequence[DraftFinding]: ...


class ForecastCheck(RegisteredCheck, Protocol):
    def run(
        self, graph: ResolvedGraph, forecast: object, world: CompileWorld
    ) -> Sequence[DraftFinding]: ...


class Setting(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def pointer(self) -> str: ...

    @property
    def rule(self) -> SettingRule: ...

    def bottom(self, world: CompileWorld | None) -> object | None: ...

    def narrows(self, nearer: object, inherited: object) -> bool: ...

    def merge(
        self, items: Sequence[object], dropped: Sequence[str], nearer: object
    ) -> tuple[Sequence[object], Sequence[str]]: ...


class LayerKey(Protocol):
    @property
    def pointer(self) -> str: ...

    @property
    def layer(self) -> Layer: ...

    def values(self, item: CatalogItem) -> Mapping[str, object]: ...


class SchemaFragment(Protocol):
    @property
    def owner(self) -> str: ...

    @property
    def applies_to(self) -> str: ...

    @property
    def document(self) -> Mapping[str, object]: ...

    @property
    def references(self) -> Sequence[FragmentReference]: ...

    @property
    def expressions(self) -> Sequence[FragmentExpression]: ...

    @property
    def expands(self) -> str | None: ...

    @property
    def body(self) -> str | None: ...

    @property
    def callee(self) -> str | None: ...

    @property
    def layers(self) -> Sequence[LayerKey]: ...

    @property
    def settings(self) -> Sequence[Setting]: ...

    @property
    def needs_output(self) -> bool: ...

    @property
    def opens_session(self) -> bool: ...

    @property
    def allows_sources(self) -> frozenset[str]: ...

    @property
    def never_authored(self) -> Sequence[str]:
        """The written forms of a selector that is never authored, as regular expressions
        searched in a binding source (13 gives the forms; reading 18)."""
        ...

    def loosens(self, field: str, mine: object, theirs: object) -> bool:
        """Whether an author's value of a field this fragment owns (13's `digest`) loosens the
        contract profile's (A4's table; reading 18)."""
        ...

    def facts_given(
        self, stage: StageDecl, world: CompileWorld | None
    ) -> Mapping[str, FactType]: ...

    def expand(self, part: Mapping[str, object], where: JsonPointer) -> Sequence[StageDecl]: ...

    def promises(
        self, stage: StageDecl, world: CompileWorld | None
    ) -> Mapping[str, ResolvedOutputContract]: ...


@dataclass(frozen=True)
class StaticFragment:
    """A schema fragment that is data only: no expansion, no facts given, no promises."""

    owner: str
    applies_to: str
    document: Mapping[str, object]
    references: Sequence[FragmentReference] = ()
    expressions: Sequence[FragmentExpression] = ()
    expands: str | None = None
    body: str | None = None
    callee: str | None = None
    layers: Sequence[LayerKey] = ()
    settings: Sequence[Setting] = ()
    needs_output: bool = False
    opens_session: bool = False
    allows_sources: frozenset[str] = field(default_factory=frozenset)
    never_authored: Sequence[str] = ()

    def loosens(self, field: str, mine: object, theirs: object) -> bool:
        return False

    def facts_given(self, stage: StageDecl, world: CompileWorld | None) -> Mapping[str, FactType]:
        return {}

    def expand(self, part: Mapping[str, object], where: JsonPointer) -> Sequence[StageDecl]:
        return ()

    def promises(
        self, stage: StageDecl, world: CompileWorld | None
    ) -> Mapping[str, ResolvedOutputContract]:
        return {}
