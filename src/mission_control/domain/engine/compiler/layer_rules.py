"""Pass 8, `layers` (03, A3): every setting combined by one rule, each effective value with the
layer that set it (R-03-22).

A single value takes the nearest layer; a list adds up and a nearer layer may drop a named item;
an authority setting only narrows. The layers from the bottom: instruction part, agent profile,
harness profile, workflow profile, the workflow's own fields, (in `compile_fragment`) the host
stage, the stage's own fields. A profile layer exists only where a fragment declares the key that
names it (7.4, `layers`; O-03-23); until then the layers are `built_in`, `workflow` and `stage`.
The settings are the base schema's and every `Setting` a fragment declares.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from mission_control.domain.engine.compiler.compile_state import Compilation, PlannedStage
from mission_control.domain.engine.compiler.compile_types import (
    CompileWorld,
    EffectiveValue,
    Layer,
    LayerValues,
)
from mission_control.domain.engine.compiler.findings import DraftFinding, Remedy
from mission_control.domain.engine.compiler.fragment_places import match, matches, places
from mission_control.domain.engine.compiler.manifest_pointer import join
from mission_control.domain.engine.compiler.manifest_types import JsonPointer, Ref
from mission_control.domain.engine.compiler.names_and_lock import item_of

LAYER_ORDER: tuple[Layer, ...] = (
    "built_in",
    "instruction_part",
    "agent_profile",
    "harness_profile",
    "workflow_profile",
    "contract_profile",
    "transfer_profile",
    "workflow",
    "host_stage",
    "stage",
)


@dataclass(frozen=True)
class Written:
    layer: Layer
    value: object
    where: JsonPointer


class AnySetting(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def rule(self) -> str: ...

    def bottom(self, world: CompileWorld | None) -> object | None: ...

    def narrows(self, nearer: object, inherited: object) -> bool: ...

    def merge(
        self, items: Sequence[object], dropped: Sequence[str], nearer: object
    ) -> tuple[Sequence[object], Sequence[str]]: ...


@dataclass(frozen=True)
class BaseSetting:
    """A setting of the base schema (5.5): its rule, and its bottom when no layer sets it."""

    name: str
    rule: str  # single or authority
    default: object | None = None

    def bottom(self, world: CompileWorld | None) -> object | None:
        return self.default

    def narrows(self, nearer: object, inherited: object) -> bool:
        if self.name == "max_sessions":
            return isinstance(nearer, int) and isinstance(inherited, int) and nearer <= inherited
        if self.name == "gated_tool_classes":
            return set(_seq(inherited)) <= set(_seq(nearer))
        return True

    def merge(
        self, items: Sequence[object], dropped: Sequence[str], nearer: object
    ) -> tuple[Sequence[object], Sequence[str]]:
        return [*items, *_seq(nearer)], dropped


def _seq(value: object) -> Sequence[object]:
    return value if isinstance(value, list | tuple) else ()


WORKFLOW_SETTINGS = (
    BaseSetting("provider", "single"),
    BaseSetting("model", "single"),
    BaseSetting("fail_fast", "single", False),
    BaseSetting("transfer.profile", "single"),
    BaseSetting("max_sessions", "authority"),
    BaseSetting("gated_tool_classes", "authority", ()),
)
STAGE_SETTINGS = (
    BaseSetting("attempts", "single", 1),
    BaseSetting("on_reject", "single"),
    BaseSetting("on_fail", "single"),
)
REF_SETTINGS = ("provider", "model", "transfer.profile")


def combine(
    setting: AnySetting,
    by_layer: Sequence[Written],
    state: Compilation,
    widened: str,
    subject: str,
) -> EffectiveValue | None:
    """A3's `combine`: `by_layer` from the bottom, only the layers that set the value."""
    if setting.rule == "authority":
        bound, set_by = setting.bottom(state.world), "built_in"  # 1.
        for written in by_layer:
            if bound is not None and not setting.narrows(written.value, bound):
                what = (
                    f"`{setting.name}` is {_show(written.value)} here, wider than the "
                    f"inherited {_show(bound)}."
                )
                why = "A stage narrows what it inherits and never widens it."
                if widened == "PLANNER_GRAPH_TOO_WIDE":
                    why = (
                        "A planner stage's graph may never hold more than the stage that hosts it."
                    )
                text = "Narrow the value, or change the inherited layer."
                if _already(state, widened, setting.name, written.where):
                    continue
                state.add(
                    DraftFinding(widened, setting.name, written.where, what, why, Remedy(text)),
                    step=8,
                    subject=subject,
                )
                continue  # 2.
            bound, set_by = written.value, written.layer  # 3.
        return None if bound is None else EffectiveValue(_frozen(bound), set_by)  # type: ignore[arg-type]
    if not by_layer:
        default = setting.bottom(state.world)  # 4.
        return None if default is None else EffectiveValue(_frozen(default), "built_in")
    if setting.rule == "list":
        items: Sequence[object] = []
        dropped: Sequence[str] = []
        for written in by_layer:
            items, dropped = setting.merge(items, dropped, written.value)  # 5.
        return EffectiveValue(_frozen(list(items)), by_layer[-1].layer, tuple(dropped))
    last = by_layer[-1]  # 6. the nearest layer wins
    return EffectiveValue(_frozen(last.value), last.layer)


def _already(state: Compilation, code: str, reason: str, where: str) -> bool:
    """A value one layer writes is judged once, whichever stage inherits it."""
    return any(
        f.step == 8 and (f.draft.code, f.draft.reason, f.draft.where) == (code, reason, where)
        for f in state.findings.items
    )


def _frozen(value: object) -> object:
    return tuple(value) if isinstance(value, list) else value


def _show(value: object) -> str:
    if isinstance(value, list | tuple):
        return "[" + ", ".join(str(v) for v in value) + "]"
    return f"`{value}`"


# --- what each layer writes ----------------------------------------------------------------------


def _base_workflow(state: Compilation) -> dict[str, Written]:
    written: dict[str, Written] = {}
    if state.manifest is None:
        return written
    workflow = state.manifest.workflow
    environment = workflow.environment
    if environment is not None:
        for name in ("provider", "model", "max_sessions"):
            value = getattr(environment, name)
            if value is not None:
                written[name] = Written("workflow", value, join("/workflow/environment", name))
    if workflow.transfer is not None and workflow.transfer.profile is not None:
        written["transfer.profile"] = Written(
            "workflow", workflow.transfer.profile, JsonPointer("/workflow/transfer/profile")
        )
    if workflow.fail_fast is not None:
        written["fail_fast"] = Written(
            "workflow", workflow.fail_fast, JsonPointer("/workflow/fail_fast")
        )
    if workflow.gated_tool_classes:
        written["gated_tool_classes"] = Written(
            "workflow",
            tuple(workflow.gated_tool_classes),
            JsonPointer("/workflow/gated_tool_classes"),
        )
    return written


def _base_stage(stage: PlannedStage) -> dict[str, Written]:
    written: dict[str, Written] = {}
    decl = stage.decl
    own = stage.expanded_from is None
    if decl.environment is not None:
        for name in ("provider", "model"):
            value = getattr(decl.environment, name)
            if value is not None:
                where = join(stage.where, "environment", name) if own else stage.where
                written[name] = Written("stage", value, where)
    for name in ("attempts", "on_reject", "on_fail"):
        value = getattr(decl, name)
        if value is not None:
            written[name] = Written("stage", value, join(stage.where, name) if own else stage.where)
    return written


def _fragment_settings(state: Compilation) -> list[tuple[Any, Any]]:
    from mission_control.domain.engine.compiler.graph_passes import _fragments

    return [(f, s) for f in _fragments(state) for s in f.settings]


def _setting_layers(
    state: Compilation, settings: list[tuple[Any, Any]]
) -> tuple[dict[str, Written], dict[int, dict[str, Written]]]:
    """What the workflow and each stage write of each fragment's setting, by setting name."""
    workflow: dict[str, Written] = {}
    by_stage: dict[int, dict[str, Written]] = {}
    for fragment, setting in settings:
        for place in places(state, fragment.applies_to):
            for found in match(state, place, setting.pointer):
                if place.stage is None:
                    workflow[setting.name] = Written("workflow", found.value, found.where)
                else:
                    index = state.index_of(place.stage)
                    by_stage.setdefault(index, {})[setting.name] = Written(
                        "stage", found.value, found.where
                    )
    return workflow, by_stage


def _profile_layers(
    state: Compilation,
) -> tuple[list[tuple[Layer, dict[str, object], JsonPointer]], dict[int, list[Any]]]:
    """The values each profile layer gives, from the item a key a fragment declares names."""
    from mission_control.domain.engine.compiler.graph_passes import _fragments

    workflow: list[tuple[Layer, dict[str, object], JsonPointer]] = []
    by_stage: dict[int, list[tuple[Layer, dict[str, object], JsonPointer]]] = {}
    for fragment in _fragments(state):
        for key in fragment.layers:
            for found in matches(state, fragment.applies_to, key.pointer):
                if not isinstance(found.value, str):
                    continue
                item = state.items.get(Ref(found.value))
                if item is None:
                    continue
                values = dict(key.values(item))
                entry = (key.layer, values, found.where)
                if found.stage is None:
                    workflow.append(entry)
                else:
                    by_stage.setdefault(state.index_of(found.stage), []).append(entry)
    return workflow, by_stage


def _ordered(entries: Sequence[Written]) -> list[Written]:
    return sorted(entries, key=lambda w: LAYER_ORDER.index(w.layer))


def combine_layers(state: Compilation) -> None:
    widened = "PLANNER_GRAPH_TOO_WIDE" if state.host is not None else "ENVIRONMENT_WIDENED"
    fragment_settings = _fragment_settings(state)
    settings: list[AnySetting] = [*WORKFLOW_SETTINGS]
    settings += [s for _, s in fragment_settings]
    stage_only: list[AnySetting] = [*STAGE_SETTINGS]
    workflow_written = _base_workflow(state)
    fragment_workflow, fragment_stages = _setting_layers(state, fragment_settings)
    workflow_written.update(fragment_workflow)
    profiles_workflow, profiles_stage = _profile_layers(state)

    def from_profiles(entries: Sequence[Any], name: str) -> list[Written]:
        return [
            Written(layer, values[name], where)
            for layer, values, where in entries
            if name in values
        ]

    host: dict[str, Written] = {}
    if state.host is not None:
        _host_items(state)
        for name, value in state.host.environment.values.items():
            host[name] = Written("host_stage", value.value, JsonPointer(""))
    values: dict[str, EffectiveValue] = {}
    for setting in settings:
        layers = from_profiles(profiles_workflow, setting.name)
        own = workflow_written.get(setting.name)
        if own is not None:
            layers.append(own)
        effective = combine(setting, _ordered(layers), state, widened, "")
        if effective is not None:
            values[setting.name] = effective
    state.workflow_values = LayerValues(values)
    if "transfer.profile" not in values and state.host is None:
        what = "The workflow names no transfer profile, and no profile layer gives one."
        text = "Write `transfer.profile` on the workflow, or name a profile layer that gives one."
        where = JsonPointer("/workflow/transfer/profile")
        state.add(DraftFinding("VALUE_MISSING", None, where, what, "", Remedy(text)), step=8)
    for index, stage in enumerate(state.stages):
        own_stage = _base_stage(stage)
        own_stage.update(fragment_stages.get(index, {}))
        stage_values: dict[str, EffectiveValue] = {}
        for setting in (*settings, *stage_only):
            layers = from_profiles(profiles_workflow, setting.name)
            layers += from_profiles(profiles_stage.get(index, []), setting.name)
            for written in (workflow_written.get(setting.name), host.get(setting.name)):
                if written is not None:
                    layers.append(written)
            if setting.name in own_stage:
                layers.append(own_stage[setting.name])
            if any(w.layer == "host_stage" for w in layers):
                # A fragment stage on the host's values: a finding about them points at the stage.
                layers = [
                    Written(w.layer, w.value, stage.where) if w.layer == "host_stage" else w
                    for w in layers
                ]
            effective = combine(setting, _ordered(layers), state, widened, stage.address)
            if effective is not None:
                stage_values[setting.name] = effective
        stage.environment = LayerValues(stage_values)
        if not (stage.whole and stage.first):
            continue
        _stage_provider(state, stage, stage_values)


def _host_items(state: Compilation) -> None:
    """The items the host stage's values name, read from the lock, with no finding: they were
    resolved when the host was compiled (A11)."""
    assert state.host is not None
    world = state.world
    for value in state.host.environment.values.values():
        if isinstance(value.value, str) and "@" in value.value:
            ref = Ref(value.value)
            item = item_of(world, ref)
            if item is not None:
                state.items.setdefault(ref, item)
                if world is not None and world.lock is not None and ref in world.lock.entries:
                    state.entries.setdefault(ref, world.lock.entries[ref])


def _stage_provider(
    state: Compilation, stage: PlannedStage, values: dict[str, EffectiveValue]
) -> None:
    provider = values.get("provider")
    if provider is not None and stage.opens_session:
        if state.host is not None and provider.set_by == "host_stage":
            stage.provider = state.host.provider
        else:
            entry = state.entries.get(Ref(str(provider.value)))
            stage.provider = entry.exact if entry is not None else None
    if not stage.opens_session or state.world is None:
        return
    for name in ("provider", "model"):
        if name not in values:
            what = (
                f"Stage `{stage.decl.key}` opens an agent session, and no layer gives it a {name}."
            )
            text = (
                f"Write `environment.{name}` on the workflow or the stage, or name a profile "
                "layer that gives one."
            )
            where = join(stage.where, "environment", name)
            state.add(DraftFinding("VALUE_MISSING", None, where, what, "", Remedy(text)), step=8)


__all__ = ["LAYER_ORDER", "REF_SETTINGS", "combine_layers"]
