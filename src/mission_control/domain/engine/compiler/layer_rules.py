"""Pass 8, `layers` (03, A3): every setting combined by one rule, each effective value with the
layer
that set it (R-03-22).

A single value takes the nearest layer; a list adds up and a nearer layer may drop a named item; an
authority setting only narrows. Until 08 registers the keys that name the profile layers (O-03-23),
the layers are `built_in`, `workflow` and `stage`; in `compile_fragment` the host stage's values are
the layer `host_stage`, under the fragment stage's own.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from mission_control.domain.engine.compiler.compile_state import Compilation, PlannedStage
from mission_control.domain.engine.compiler.compile_types import EffectiveValue, Layer, LayerValues
from mission_control.domain.engine.compiler.findings import DraftFinding, Remedy
from mission_control.domain.engine.compiler.manifest_pointer import join
from mission_control.domain.engine.compiler.manifest_types import JsonPointer, Ref
from mission_control.domain.engine.compiler.names_and_lock import item_of

Written = tuple[Layer, object, JsonPointer]


@dataclass(frozen=True)
class BaseSetting:
    """A setting of the base schema (5.5): its rule, and its bottom when no layer sets it."""

    name: str
    rule: str  # single or authority
    bottom: object | None = None

    def narrows(self, nearer: object, inherited: object) -> bool:
        if self.name == "max_sessions":
            return isinstance(nearer, int) and isinstance(inherited, int) and nearer <= inherited
        if self.name == "gated_tool_classes":
            return set(_seq(inherited)) <= set(_seq(nearer))
        return True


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


def combine(
    setting: BaseSetting, by_layer: Sequence[Written], state: Compilation, widened: str
) -> EffectiveValue | None:
    """A3's `combine`: `by_layer` from the bottom, only the layers that set the value."""
    if setting.rule == "authority":
        bound, set_by = setting.bottom, "built_in"  # 1.
        for layer, value, where in by_layer:
            if bound is not None and not setting.narrows(value, bound):
                what = f"`{setting.name}` is {value!r} here, wider than the inherited {bound!r}."
                why = "A stage narrows what it inherits and never widens it."
                text = "Narrow the value, or change the inherited layer."
                state.add(
                    DraftFinding(widened, setting.name, where, what, why, Remedy(text)), step=8
                )
                continue
            bound, set_by = value, layer  # 3.
        return None if bound is None else EffectiveValue(_frozen(bound), set_by)  # type: ignore[arg-type]
    if not by_layer:
        return None if setting.bottom is None else EffectiveValue(setting.bottom, "built_in")  # 4.
    layer, value, _ = by_layer[-1]  # 6. the nearest layer wins
    return EffectiveValue(_frozen(value), layer)


def _frozen(value: object) -> object:
    return tuple(value) if isinstance(value, list) else value


def _workflow_layer(state: Compilation) -> dict[str, Written]:
    written: dict[str, Written] = {}
    if state.manifest is None:
        return written
    workflow = state.manifest.workflow
    environment = workflow.environment
    if environment is not None:
        for name in ("provider", "model", "max_sessions"):
            value = getattr(environment, name)
            if value is not None:
                written[name] = ("workflow", value, join("/workflow/environment", name))
    if workflow.transfer is not None and workflow.transfer.profile is not None:
        written["transfer.profile"] = (
            "workflow",
            workflow.transfer.profile,
            JsonPointer("/workflow/transfer/profile"),
        )
    if workflow.fail_fast is not None:
        written["fail_fast"] = ("workflow", workflow.fail_fast, JsonPointer("/workflow/fail_fast"))
    if workflow.gated_tool_classes:
        written["gated_tool_classes"] = (
            "workflow",
            tuple(workflow.gated_tool_classes),
            JsonPointer("/workflow/gated_tool_classes"),
        )
    return written


def _stage_layer(stage: PlannedStage) -> dict[str, Written]:
    written: dict[str, Written] = {}
    decl = stage.decl
    if decl.environment is not None:
        for name in ("provider", "model"):
            value = getattr(decl.environment, name)
            if value is not None:
                written[name] = ("stage", value, join(stage.where, "environment", name))
    for name in ("attempts", "on_reject", "on_fail"):
        value = getattr(decl, name)
        if value is not None:
            written[name] = ("stage", value, join(stage.where, name))
    return written


def combine_layers(state: Compilation) -> None:
    widened = "PLANNER_GRAPH_TOO_WIDE" if state.host is not None else "ENVIRONMENT_WIDENED"
    workflow_layer = _workflow_layer(state)
    host_layer: dict[str, Written] = {}
    if state.host is not None:
        for name, value in state.host.environment.values.items():
            host_layer[name] = ("host_stage", value.value, JsonPointer(""))
            if isinstance(value.value, str) and "@" in value.value:
                item = item_of(state.world, Ref(value.value))
                if item is not None:
                    state.items.setdefault(Ref(value.value), item)
                    entry = (
                        state.world.lock.entries.get(Ref(value.value))
                        if state.world and state.world.lock
                        else None
                    )
                    if entry is not None:
                        state.entries.setdefault(Ref(value.value), entry)
    values: dict[str, EffectiveValue] = {}
    for setting in WORKFLOW_SETTINGS:
        layers = [w for w in (host_layer.get(setting.name), workflow_layer.get(setting.name)) if w]
        effective = combine(setting, layers, state, widened)
        if effective is not None:
            values[setting.name] = effective
    state.workflow_values = LayerValues(values)
    if "transfer.profile" not in values and state.host is None:
        what = "The workflow names no transfer profile, and no profile layer gives one."
        text = "Write `transfer.profile` on the workflow, or name a profile layer that gives one."
        state.add(
            DraftFinding(
                "VALUE_MISSING",
                None,
                JsonPointer("/workflow/transfer/profile"),
                what,
                "",
                Remedy(text),
            ),
            step=8,
        )
    for stage in state.stages:
        own = _stage_layer(stage)
        stage_values = dict(values)
        for setting in (*WORKFLOW_SETTINGS, *STAGE_SETTINGS):
            layers = [
                w
                for w in (
                    host_layer.get(setting.name),
                    workflow_layer.get(setting.name),
                    own.get(setting.name),
                )
                if w
            ]
            if state.host is not None and setting.name in ("provider", "model"):
                # A fragment stage on the host's provider: the provider's finding points at the
                # stage.
                layers = [
                    (lay, v, stage.where if lay == "host_stage" else w) for lay, v, w in layers
                ]
            effective = combine(setting, layers, state, widened)
            if effective is not None:
                stage_values[setting.name] = effective
            else:
                stage_values.pop(setting.name, None)
        stage.environment = LayerValues(stage_values)
        if not (stage.whole and stage.first):
            continue
        provider = stage_values.get("provider")
        if provider is not None:
            entry = state.entries.get(Ref(str(provider.value)))
            stage.provider = entry.exact if entry is not None and stage.opens_session else None
            if state.host is not None and provider.set_by == "host_stage" and stage.opens_session:
                stage.provider = state.host.provider
        if stage.opens_session:
            for name in ("provider", "model"):
                if name not in stage_values:
                    what = (
                        f"Stage `{stage.decl.key}` opens an agent session, and no layer gives it "
                        f"a {name}."
                    )
                    text = (
                        f"Write `environment.{name}` on the workflow or the stage, or name a "
                        "profile layer that gives one."
                    )
                    where = join(stage.where, "environment", name)
                    state.add(
                        DraftFinding("VALUE_MISSING", None, where, what, "", Remedy(text)), step=8
                    )
