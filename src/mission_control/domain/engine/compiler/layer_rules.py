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
from typing import Any

from mission_control.domain.engine.compiler.accepted_names import find_item
from mission_control.domain.engine.compiler.compile_state import Compilation, PlannedStage
from mission_control.domain.engine.compiler.compile_types import (
    CompileWorld,
    EffectiveValue,
    Layer,
    LayerValues,
)
from mission_control.domain.engine.compiler.findings import DraftFinding, Remedy
from mission_control.domain.engine.compiler.fragment_places import (
    find_matches,
    list_places,
    match_pattern,
)
from mission_control.domain.engine.compiler.manifest_pointer import join
from mission_control.domain.engine.compiler.manifest_types import JsonPointer, Ref
from mission_control.domain.engine.compiler.registry.registered_check import (
    SchemaFragment,
    Setting,
    SettingRule,
)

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
class LayerWrite:
    layer: Layer
    value: object
    where: JsonPointer


@dataclass(frozen=True)
class SingleSetting:
    """A setting of the base schema whose nearest layer wins (5.5), with its bottom."""

    name: str
    pointer: str
    default: object | None = None
    rule: SettingRule = "single"

    def bottom(self, world: CompileWorld | None) -> object | None:
        return self.default

    def narrows(self, nearer: object, inherited: object) -> bool:
        return True

    def merge(
        self, items: Sequence[object], dropped: Sequence[str], nearer: object
    ) -> tuple[Sequence[object], Sequence[str]]:
        return items, dropped


@dataclass(frozen=True)
class CeilingSetting(SingleSetting):
    """`max_sessions`: an authority setting that narrows when not above the inherited ceiling."""

    rule: SettingRule = "authority"

    def narrows(self, nearer: object, inherited: object) -> bool:
        return isinstance(nearer, int) and isinstance(inherited, int) and nearer <= inherited


@dataclass(frozen=True)
class ClassesSetting(SingleSetting):
    """`gated_tool_classes`: an authority setting that narrows when a superset of the inherited
    classes."""

    rule: SettingRule = "authority"

    def narrows(self, nearer: object, inherited: object) -> bool:
        return set(_seq(inherited)) <= set(_seq(nearer))


def _seq(value: object) -> Sequence[object]:
    return value if isinstance(value, list | tuple) else ()


WORKFLOW_SETTINGS: tuple[Setting, ...] = (
    SingleSetting("provider", "environment/provider"),
    SingleSetting("model", "environment/model"),
    SingleSetting("fail_fast", "fail_fast", False),
    SingleSetting("transfer.profile", "transfer/profile"),
    CeilingSetting("max_sessions", "environment/max_sessions"),
    ClassesSetting("gated_tool_classes", "gated_tool_classes", ()),
)
STAGE_SETTINGS: tuple[Setting, ...] = (
    SingleSetting("attempts", "attempts", 1),
    SingleSetting("on_reject", "on_reject"),
    SingleSetting("on_fail", "on_fail"),
)
REF_SETTINGS = ("provider", "model", "transfer.profile")


def combine(
    setting: Setting,
    by_layer: Sequence[LayerWrite],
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
                text = "Narrow the value, or change the inherited layer."
                if widened == "PLANNER_GRAPH_TOO_WIDE":  # 5.9: the host stage is not the author's
                    why = (
                        "A planner stage's graph may never hold more than the stage that hosts it."
                    )
                    text = "Narrow the value."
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


def _base_workflow(state: Compilation) -> dict[str, LayerWrite]:
    written: dict[str, LayerWrite] = {}
    if state.manifest is None:
        return written
    workflow = state.manifest.workflow
    environment = workflow.environment
    if environment is not None:
        for name in ("provider", "model", "max_sessions"):
            value = getattr(environment, name)
            if value is not None:
                written[name] = LayerWrite("workflow", value, join("/workflow/environment", name))
    if workflow.transfer is not None and workflow.transfer.profile is not None:
        written["transfer.profile"] = LayerWrite(
            "workflow", workflow.transfer.profile, JsonPointer("/workflow/transfer/profile")
        )
    if workflow.fail_fast is not None:
        written["fail_fast"] = LayerWrite(
            "workflow", workflow.fail_fast, JsonPointer("/workflow/fail_fast")
        )
    if workflow.gated_tool_classes:
        written["gated_tool_classes"] = LayerWrite(
            "workflow",
            tuple(workflow.gated_tool_classes),
            JsonPointer("/workflow/gated_tool_classes"),
        )
    return written


def _base_stage(stage: PlannedStage) -> dict[str, LayerWrite]:
    written: dict[str, LayerWrite] = {}
    decl = stage.decl
    own = stage.expanded_from is None
    if decl.environment is not None:
        for name in ("provider", "model"):
            value = getattr(decl.environment, name)
            if value is not None:
                where = join(stage.where, "environment", name) if own else stage.where
                written[name] = LayerWrite("stage", value, where)
    for name in ("attempts", "on_reject", "on_fail"):
        value = getattr(decl, name)
        if value is not None:
            written[name] = LayerWrite(
                "stage", value, join(stage.where, name) if own else stage.where
            )
    return written


def _fragment_settings(state: Compilation) -> list[tuple[SchemaFragment, Setting]]:

    return [(f, s) for f in state.registries.fragments() for s in f.settings]


def _setting_layers(
    state: Compilation, settings: list[tuple[SchemaFragment, Setting]]
) -> tuple[dict[str, LayerWrite], dict[int, dict[str, LayerWrite]]]:
    """What the workflow and each stage write of each fragment's setting, by setting name."""
    workflow: dict[str, LayerWrite] = {}
    by_stage: dict[int, dict[str, LayerWrite]] = {}
    for fragment, setting in settings:
        for place in list_places(state, fragment.applies_to):
            for found in match_pattern(state, place, setting.pointer):
                if place.stage is None:
                    workflow[setting.name] = LayerWrite("workflow", found.value, found.where)
                else:
                    index = state.find_index(place.stage)
                    by_stage.setdefault(index, {})[setting.name] = LayerWrite(
                        "stage", found.value, found.where
                    )
    return workflow, by_stage


def _profile_layers(
    state: Compilation,
) -> tuple[list[tuple[Layer, dict[str, object], JsonPointer]], dict[int, list[Any]]]:
    """The values each profile layer gives, from the item a key a fragment declares names."""

    workflow: list[tuple[Layer, dict[str, object], JsonPointer]] = []
    by_stage: dict[int, list[tuple[Layer, dict[str, object], JsonPointer]]] = {}
    for fragment in state.registries.fragments():
        for key in fragment.layers:
            for found in find_matches(state, fragment.applies_to, key.pointer):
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
                    by_stage.setdefault(state.find_index(found.stage), []).append(entry)
    return workflow, by_stage


def _ordered(entries: Sequence[LayerWrite]) -> list[LayerWrite]:
    return sorted(entries, key=lambda w: LAYER_ORDER.index(w.layer))


def combine_layers(state: Compilation) -> None:
    widened = "PLANNER_GRAPH_TOO_WIDE" if state.host is not None else "ENVIRONMENT_WIDENED"
    fragment_settings = _fragment_settings(state)
    settings: list[Setting] = [*WORKFLOW_SETTINGS]
    settings += [s for _, s in fragment_settings]
    stage_only: list[Setting] = [*STAGE_SETTINGS]
    workflow_written = _base_workflow(state)
    fragment_workflow, fragment_stages = _setting_layers(state, fragment_settings)
    workflow_written.update(fragment_workflow)
    profiles_workflow, profiles_stage = _profile_layers(state)

    def from_profiles(entries: Sequence[Any], name: str) -> list[LayerWrite]:
        return [
            LayerWrite(layer, values[name], where)
            for layer, values, where in entries
            if name in values
        ]

    host: dict[str, LayerWrite] = {}
    if state.host is not None:
        _host_items(state)
        for name, value in state.host.environment.values.items():
            host[name] = LayerWrite("host_stage", value.value, JsonPointer(""))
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
                    LayerWrite(w.layer, w.value, stage.where) if w.layer == "host_stage" else w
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
            item = find_item(world, ref)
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
