"""The compiler's four registries (03, 7.3): kinds, schema fragments, checks and codes, with each
kind's standard outputs.

They are filled when the process starts, from code, and closed before the first call (invariant 9):
`close` is called by the compiler's first call, and a registration after it raises. An owner's
registration of a kind (or of a kind's standard outputs, or of a kind's fragment) replaces 03's,
whatever the order of the two; any other second registration raises at start.

What the registries hold does not depend on the order of registration (7.3; 18.6): a check's
`codes` are checked when the registries close, so an owner may register a check naming 03's codes
before 03 registers them; the reasons a fragment's authority settings add to two of 03's codes
are read when the code is read; and every list is returned in an order of its own.

`registries_of_03()` is what 03 registers at build step 2: all eleven kinds, only `agent` with a
runtime; `AGENT_STANDARD_OUTPUTS`; and 03's codes.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Literal, cast

from mission_control.domain.engine.compiler.base_schema import (
    FRAGMENT_PLACES,
    KIND_PLACE,
    PLACE_DEFS,
    base_schema,
)
from mission_control.domain.engine.compiler.compile_types import (
    CodeEntry,
    KindEntry,
    ResolvedOutputContract,
)
from mission_control.domain.engine.compiler.findings import CodeTerms, DraftFinding
from mission_control.domain.engine.compiler.manifest_types import KINDS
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
from mission_control.domain.engine.compiler.supply_links import LINKS
from mission_control.domain.engine.compiler.template_slots import SLOTS

# The two codes whose reasons grow by the registered authority settings (5.9).
WIDENING_CODES = ("ENVIRONMENT_WIDENED", "PLANNER_GRAPH_TOO_WIDE")

# The owner of each kind's own fields (5.3), by the specification's key where a section gives
# it; 12, 14 and 23 are given no key yet, so their number stands (reading 24).
KIND_OWNERS = dict.fromkeys(KINDS, "12") | {
    "agent": "08-agent-configuration",
    "checkpoint": "14",
    "knowledge": "23",
}


class RegistrationError(Exception):
    """A second registration, or a registration after the registries were closed: a defect at the
    process's start, which names the registration."""


class RegistryError(RegistrationError):
    """A defect of the registry of codes at a call: a code that is not registered, a refusal's code
    registered with no kind, or a check that returned a code outside its own `codes`. It reaches
    the caller as 01's INTERNAL_ERROR (7.3, invariants 6 and 11)."""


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

    def _refuse_if_closed(self, what: str) -> None:
        if self._closed:
            raise RegistrationError(f"{what}: registered after the registries were closed")

    def register_kind(self, entry: KindEntry) -> None:
        """An owner's entry for a kind; it replaces 03's, in either order."""
        self._refuse_if_closed(f"kind {entry.kind}")
        _replace_03s(self._kinds, entry.kind, entry, by_03=False, what="kind")

    def register_kind_of_03(self, entry: KindEntry) -> None:
        self._refuse_if_closed(f"kind {entry.kind}")
        _replace_03s(self._kinds, entry.kind, entry, by_03=True, what="kind")

    def register_standard_outputs(
        self, kind: str, owner: str, outputs: Sequence[ResolvedOutputContract]
    ) -> None:
        self._refuse_if_closed(f"standard outputs of {kind}")
        _replace_03s(
            self._standard, kind, tuple(outputs), by_03=owner == OWNER, what="standard outputs"
        )

    def register_fragment(self, fragment: SchemaFragment) -> None:
        self._refuse_if_closed(f"fragment of {fragment.owner} at {fragment.applies_to}")
        if fragment.applies_to.startswith(KIND_PLACE):
            kind = fragment.applies_to.removeprefix(KIND_PLACE)
            _replace_03s(
                self._kind_fragments, kind, fragment, by_03=fragment.owner == OWNER, what="fragment"
            )
            return
        if fragment.applies_to not in FRAGMENT_PLACES:
            raise RegistrationError(
                f"the fragment of {fragment.owner} applies to `{fragment.applies_to}`, which is "
                f"none of the places {', '.join(FRAGMENT_PLACES)} and no `{KIND_PLACE}<kind>`"
            )
        added = _keys_of(fragment)
        for other in self._place_fragments:
            if other.applies_to == fragment.applies_to and added & _keys_of(other):
                twice = ", ".join(sorted(added & _keys_of(other)))
                raise RegistrationError(
                    f"a second registration of the key {twice} at {fragment.applies_to}"
                )
        self._place_fragments.append(fragment)

    def register_check(self, check: RegisteredCheck) -> None:
        """A check; each of its `codes` must be registered by the time the registries close
        (7.4), in whichever order the two are registered."""
        self._refuse_if_closed(f"check {check.name}")
        if check.name in self._checks:
            raise RegistrationError(f"a second registration of the check {check.name}")
        self._checks[check.name] = check

    def register_code(self, code: CodeEntry) -> None:
        self._refuse_if_closed(f"code {code.code}")
        if code.code in self._codes:
            raise RegistrationError(f"a second registration of the code {code.code}")
        self._codes[code.code] = code

    def close(self) -> None:
        """Close the registries; the compiler's first call does it (7.3, invariant 9). A check
        naming a code that is not registered, or a fragment of a kind that is not, is a defect at
        start: it raises, and the registries stay open."""
        if self._closed:
            return
        for kind in sorted(set(self._kind_fragments) - set(self._kinds)):
            owner = self._kind_fragments[kind].value.owner
            raise RegistrationError(
                f"the fragment of {owner} applies to `{KIND_PLACE}{kind}`, a kind not registered"
            )
        for check in self.all_checks():
            missing = [code for code in check.codes if code not in self._codes]
            if missing:
                raise RegistrationError(
                    f"the check {check.name} names codes that are not registered: "
                    f"{', '.join(missing)}"
                )
        self._closed = True

    # --- reading ----------------------------------------------------------------------------

    def kinds(self) -> Sequence[KindEntry]:
        """Every registered kind, by name."""
        return tuple(self._kinds[kind].value for kind in sorted(self._kinds))

    def kind(self, kind: str) -> KindEntry | None:
        held = self._kinds.get(kind)
        return None if held is None else held.value

    def fragment(self, kind: str) -> SchemaFragment | None:
        held = self._kind_fragments.get(kind)
        return None if held is None else held.value

    def standard_outputs(self, kind: str) -> Sequence[ResolvedOutputContract]:
        held = self._standard.get(kind)
        return () if held is None else held.value

    def fragments(self) -> Sequence[SchemaFragment]:
        """Every registered fragment: each kind's by kind, then those of the seven places by
        (place, owner)."""
        kinds = (self._kind_fragments[kind].value for kind in sorted(self._kind_fragments))
        return (*kinds, *_sorted_places(self._place_fragments))

    def checks(self, phase: Literal["compile", "cells", "forecast"]) -> Sequence[RegisteredCheck]:
        found = [check for check in self._checks.values() if check.phase == phase]
        return tuple(sorted(found, key=lambda check: (check.owner, check.name)))

    def all_checks(self) -> Sequence[RegisteredCheck]:
        """Every registered check, of every phase, in the order (owner, name)."""
        return tuple(sorted(self._checks.values(), key=lambda check: (check.owner, check.name)))

    def compile_checks(self) -> Sequence[CompileCheck]:
        return tuple(cast(CompileCheck, check) for check in self.checks("compile"))

    def cells_checks(self) -> Sequence[CellsCheck]:
        return tuple(cast(CellsCheck, check) for check in self.checks("cells"))

    def forecast_checks(self) -> Sequence[ForecastCheck]:
        return tuple(cast(ForecastCheck, check) for check in self.checks("forecast"))

    def codes(self) -> Sequence[CodeEntry]:
        """Every registered code, by code, each as `code` reads it."""
        return tuple(self._with_setting_reasons(self._codes[code]) for code in sorted(self._codes))

    def code(self, code: str) -> CodeEntry | None:
        entry = self._codes.get(code)
        return None if entry is None else self._with_setting_reasons(entry)

    def entry(self, code: str) -> CodeEntry:
        """The code's entry. A code that is not registered is a defect (R-03-42; 7.3, invariant
        6): it raises, and no result is returned."""
        entry = self.code(code)
        if entry is None:
            raise RegistryError(f"the code {code} is not registered")
        return entry

    def _with_setting_reasons(self, entry: CodeEntry) -> CodeEntry:
        """ENVIRONMENT_WIDENED and PLANNER_GRAPH_TOO_WIDE with a reason for each authority
        setting a registered fragment declares, by its name, sorted after 03's own (5.9;
        R-03-42); whichever of the code and the fragment registered first."""
        if entry.code not in WIDENING_CODES:
            return entry
        names = {
            setting.name
            for fragment in self.fragments()
            for setting in fragment.settings
            if setting.rule == "authority"
        }
        added = sorted(names - set(entry.reasons))
        return replace(entry, reasons=(*entry.reasons, *added)) if added else entry

    def list_of(self, code: str) -> Literal["refusal", "open_item", "warning"]:
        return self.entry(code).list

    def terms(self, code: str) -> CodeTerms:
        """What completing a refusal reads of its code's entry: a refusal's code registered with
        no kind or no `retry_safe` is a defect (7.3, invariant 11)."""
        entry = self.entry(code)
        if entry.kind is None or entry.retry_safe is None:
            raise RegistryError(f"the code {code} is registered with no kind or no retry_safe")
        return CodeTerms(entry.kind, entry.retry_safe)

    def accept(self, check: RegisteredCheck, draft: DraftFinding) -> DraftFinding:
        """A draft a check returned, when its code is one of the check's `codes`; any other is a
        defect (7.3, invariant 6)."""
        if draft.code not in check.codes:
            raise RegistryError(
                f"the check {check.name} returned {draft.code}, which its codes lack"
            )
        return draft

    def manifest_schema(self) -> Mapping[str, object]:
        """The base schema with every registered fragment joined in at its place (R-03-11)."""
        schema = base_schema()
        defs: dict[str, Any] = schema["$defs"]
        stage_all_of: list[Any] = defs["stage"]["allOf"]
        with_fragment = sorted(self._kind_fragments)
        if "knowledge" in with_fragment:
            stage_properties = defs["stage"]["properties"]
            stage_all_of.append(
                {
                    "if": {"properties": {"kind": {"const": "knowledge"}}, "required": ["kind"]},
                    "else": {"properties": {"routes": stage_properties.pop("routes")}},
                }
            )
            binding = defs["binding"]
            binding["properties"].update(
                {"query": {"type": "string"}, "params": {"type": "object"}}
            )
            binding["allOf"].append(
                {
                    "if": {"properties": {"from": {"const": "knowledge"}}, "required": ["from"]},
                    "then": {"required": ["query", "params"]},
                    "else": {"not": {"anyOf": [{"required": ["query"]}, {"required": ["params"]}]}},
                }
            )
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
        for fragment in _sorted_places(self._place_fragments):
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


def _sorted_places(fragments: Sequence[SchemaFragment]) -> list[SchemaFragment]:
    return sorted(fragments, key=lambda fragment: (fragment.applies_to, fragment.owner))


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
    may register before the first call; given registries an owner already registered in (kinds,
    fragments, checks naming 03's codes), 03 registers after it, and the owner's entries stand."""
    registries = registries if registries is not None else CompilerRegistries()
    for entry in CODES_OF_03:
        registries.register_code(entry)
    for kind in KINDS:
        registries.register_kind_of_03(KindEntry(kind, KIND_OWNERS[kind], kind == "agent"))
    registries.register_fragment(SLOTS)
    registries.register_fragment(LINKS)
    registries.register_standard_outputs("agent", OWNER, AGENT_STANDARD_OUTPUTS)
    return registries
