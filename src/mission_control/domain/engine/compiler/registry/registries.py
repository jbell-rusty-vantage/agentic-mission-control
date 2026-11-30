"""The compiler's four registries (03, 7.3): kinds, schema fragments, checks and codes, with each
kind's standard outputs.

They are filled when the process starts, from code, and closed before the first call (invariant 9):
`close` is called by the compiler's first call, and a registration after it raises. An owner's
registration of a kind (or of a kind's standard outputs, or of a kind's fragment) replaces 03's,
whatever the order of the two; any other second registration raises at start.

`registries_of_03()` is what 03 registers at build step 2: all eleven kinds, only `agent` with a
runtime; `AGENT_FRAGMENT`; `AGENT_STANDARD_OUTPUTS`; and 03's codes.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, cast

from mission_control.domain.engine.compiler.base_schema import PLACE_DEFS, base_schema
from mission_control.domain.engine.compiler.compile_types import (
    CodeEntry,
    KindEntry,
    ResolvedOutputContract,
)
from mission_control.domain.engine.compiler.findings import CodeTerms
from mission_control.domain.engine.compiler.manifest_types import KINDS
from mission_control.domain.engine.compiler.registry.agent_fragment import AGENT_FRAGMENT
from mission_control.domain.engine.compiler.registry.codes import CODES_OF_03, OWNER
from mission_control.domain.engine.compiler.registry.registered_check import (
    CellsCheck,
    CompileCheck,
    ForecastCheck,
    RegisteredCheck,
    SchemaFragment,
)
from mission_control.domain.engine.compiler.registry.standard_outputs import (
    AGENT_STANDARD_OUTPUTS,
)

# The owner of each kind's own fields (5.3): `agent` 08, `checkpoint` 14, `knowledge` 23, the rest
# 12.
KIND_OWNERS = dict.fromkeys(KINDS, "12") | {"agent": "08", "checkpoint": "14", "knowledge": "23"}


class RegistrationError(Exception):
    """A second registration, or a registration after the registries were closed: a defect at the
    process's start, which names the registration."""


@dataclass
class _Held[T]:
    value: T
    by_03: bool


@dataclass
class CompilerRegistries:
    """The four registries of one process."""

    _kinds: dict[str, _Held[KindEntry]] = field(default_factory=dict)
    _standard: dict[str, _Held[tuple[ResolvedOutputContract, ...]]] = field(default_factory=dict)
    _kind_fragments: dict[str, _Held[SchemaFragment]] = field(default_factory=dict)
    _place_fragments: list[SchemaFragment] = field(default_factory=list)
    _checks: dict[str, RegisteredCheck] = field(default_factory=dict)
    _codes: dict[str, CodeEntry] = field(default_factory=dict)
    _closed: bool = False

    # --- registration -----------------------------------------------------------------------

    def _open(self, what: str) -> None:
        if self._closed:
            raise RegistrationError(f"{what}: registered after the registries were closed")

    def register_kind(self, entry: KindEntry) -> None:
        """An owner's entry for a kind; it replaces 03's, in either order."""
        self._open(f"kind {entry.kind}")
        _replace_03s(self._kinds, entry.kind, entry, by_03=False, what="kind")

    def register_kind_of_03(self, entry: KindEntry) -> None:
        self._open(f"kind {entry.kind}")
        _replace_03s(self._kinds, entry.kind, entry, by_03=True, what="kind")

    def register_standard_outputs(
        self, kind: str, owner: str, outputs: Sequence[ResolvedOutputContract]
    ) -> None:
        self._open(f"standard outputs of {kind}")
        _replace_03s(
            self._standard, kind, tuple(outputs), by_03=owner == OWNER, what="standard outputs"
        )

    def register_fragment(self, fragment: SchemaFragment) -> None:
        self._open(f"fragment of {fragment.owner} at {fragment.applies_to}")
        if fragment.applies_to.startswith("kind:"):
            kind = fragment.applies_to.removeprefix("kind:")
            _replace_03s(
                self._kind_fragments, kind, fragment, by_03=fragment.owner == OWNER, what="fragment"
            )
            return
        added = _keys_of(fragment)
        for other in self._place_fragments:
            if other.applies_to == fragment.applies_to and added & _keys_of(other):
                twice = ", ".join(sorted(added & _keys_of(other)))
                raise RegistrationError(
                    f"a second registration of the key {twice} at {fragment.applies_to}"
                )
        self._place_fragments.append(fragment)

    def register_check(self, check: RegisteredCheck) -> None:
        self._open(f"check {check.name}")
        if check.name in self._checks:
            raise RegistrationError(f"a second registration of the check {check.name}")
        self._checks[check.name] = check

    def register_code(self, code: CodeEntry) -> None:
        self._open(f"code {code.code}")
        if code.code in self._codes:
            raise RegistrationError(f"a second registration of the code {code.code}")
        self._codes[code.code] = code

    def close(self) -> None:
        """Close the registries; the compiler's first call does it (7.3, invariant 9)."""
        self._closed = True

    # --- reading ----------------------------------------------------------------------------

    def kinds(self) -> Sequence[KindEntry]:
        return tuple(held.value for held in self._kinds.values())

    def kind(self, kind: str) -> KindEntry | None:
        held = self._kinds.get(kind)
        return None if held is None else held.value

    def fragment(self, kind: str) -> SchemaFragment | None:
        held = self._kind_fragments.get(kind)
        return None if held is None else held.value

    def standard_outputs(self, kind: str) -> Sequence[ResolvedOutputContract]:
        held = self._standard.get(kind)
        return () if held is None else held.value

    def place_fragments(self) -> Sequence[SchemaFragment]:
        return tuple(self._place_fragments)

    def checks(self, phase: Literal["compile", "cells", "forecast"]) -> Sequence[RegisteredCheck]:
        found = [check for check in self._checks.values() if check.phase == phase]
        return tuple(sorted(found, key=lambda check: (check.owner, check.name)))

    def compile_checks(self) -> Sequence[CompileCheck]:
        return tuple(cast(CompileCheck, check) for check in self.checks("compile"))

    def cells_checks(self) -> Sequence[CellsCheck]:
        return tuple(cast(CellsCheck, check) for check in self.checks("cells"))

    def forecast_checks(self) -> Sequence[ForecastCheck]:
        return tuple(cast(ForecastCheck, check) for check in self.checks("forecast"))

    def codes(self) -> Sequence[CodeEntry]:
        return tuple(self._codes.values())

    def code(self, code: str) -> CodeEntry | None:
        return self._codes.get(code)

    def terms(self, code: str) -> CodeTerms:
        """What completing a finding reads of its code's entry. A code that is not registered is
        a defect (R-03-42): it raises."""
        entry = self._codes.get(code)
        if entry is None:
            raise RegistrationError(f"the code {code} is not registered")
        return CodeTerms(entry.kind, entry.retry_safe)

    def manifest_schema(self) -> Mapping[str, object]:
        """The base schema with every registered fragment joined in at its place (R-03-11)."""
        schema = base_schema()
        defs: dict[str, Any] = schema["$defs"]
        stage_all_of: list[Any] = defs["stage"]["allOf"]
        with_fragment = sorted(self._kind_fragments)
        for kind in with_fragment:
            stage_all_of.append(
                {
                    "if": {"properties": {"kind": {"const": kind}}, "required": ["kind"]},
                    "then": copy.deepcopy(dict(self._kind_fragments[kind].value.document)),
                }
            )
        # A stage of a kind with no fragment: its own fields are not validated (A1 step 1.3).
        stage_all_of.append(
            {
                "if": {"properties": {"kind": {"enum": with_fragment}}, "required": ["kind"]},
                "else": {"additionalProperties": True},
            }
        )
        for fragment in self._place_fragments:
            document = fragment.document
            properties = document.get("properties", {})
            if not isinstance(properties, Mapping):
                properties = {}
            required = document.get("required", [])
            places = (
                [schema]
                if fragment.applies_to == "manifest"
                else [defs[name] for name in PLACE_DEFS.get(fragment.applies_to, ())]
            )
            for place in places:
                place.setdefault("properties", {}).update(copy.deepcopy(properties))
                if isinstance(required, list) and required:
                    place.setdefault("required", []).extend(required)
        return schema


def _keys_of(fragment: SchemaFragment) -> set[str]:
    properties = fragment.document.get("properties", {})
    return set(properties) if isinstance(properties, Mapping) else set()


def _replace_03s[T](
    held: dict[str, _Held[T]], key: str, value: T, *, by_03: bool, what: str
) -> None:
    before = held.get(key)
    if before is None:
        held[key] = _Held(value, by_03)
    elif before.by_03 and not by_03:
        held[key] = _Held(value, by_03)  # the owner's replaces 03's
    elif not before.by_03 and by_03:
        return  # 03's, after the owner's: the owner's stands
    else:
        raise RegistrationError(f"a second registration of the {what} {key}")


def registries_of_03(registries: CompilerRegistries | None = None) -> CompilerRegistries:
    """The registries as 03 fills them at build step 2, still open, so that an owner or a test
    may register before the first call; given registries an owner already registered in, 03
    registers after it, and the owner's kinds stand."""
    registries = registries if registries is not None else CompilerRegistries()
    for kind in KINDS:
        registries.register_kind_of_03(KindEntry(kind, KIND_OWNERS[kind], kind == "agent"))
    registries.register_fragment(AGENT_FRAGMENT)
    registries.register_standard_outputs("agent", OWNER, AGENT_STANDARD_OUTPUTS)
    for entry in CODES_OF_03:
        registries.register_code(entry)
    return registries
