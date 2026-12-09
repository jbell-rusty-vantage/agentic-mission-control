"""The deterministic renderer and seven scope comparisons of a launch plan (04, A3)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Literal, cast, get_args

from mission_control.domain.engine.canonical_json import decode_value
from mission_control.domain.engine.compiler.compile_types import Address
from mission_control.domain.launch.launch_types import (
    RENDERER_VERSION,
    ChangedLine,
    ChangeItem,
    ChangeKind,
    ChangeResult,
    EffectiveRunConfiguration,
    ForecastLine,
    HashLine,
    LaunchPlan,
    PlanStage,
)
from mission_control.domain.surface.edge_types import JsonValue


def items_of(kind: ChangeKind, config: EffectiveRunConfiguration) -> Mapping[str, JsonValue]:
    stable = config.stable
    if kind == "providers_and_models":
        refs: dict[str, JsonValue] = {}
        for address, stage in stable.stages.items():
            if stage.provider is not None and stage.model is not None:
                refs[f"{address} provider"] = stage.provider.ref
                refs[f"{address} model"] = stage.model
        return refs
    if kind == "budget":
        return {f"ceiling {name}": value for name, value in stable.ceilings.items()}
    if kind == "publication_targets":
        return dict(stable.publication_targets or {})
    if kind == "keys":
        return dict.fromkeys(stable.secrets, "secret")
    if kind == "hosts":
        return dict.fromkeys(stable.hosts, "host")
    if kind == "data_class" and stable.data_class is not None:
        return {"data_class": stable.data_class}
    return {}


def _changed(
    kind: ChangeKind, new: Mapping[str, JsonValue], old: Mapping[str, JsonValue]
) -> tuple[ChangeItem, ...]:
    items: list[ChangeItem] = []
    for name in sorted(old.keys() | new.keys()):
        if name not in old:
            items.append(ChangeItem(name, "added", None, new[name]))
        elif name not in new:
            items.append(ChangeItem(name, "removed", old[name], None))
        elif old[name] != new[name]:
            if kind == "budget":
                before, after = old[name], new[name]
                assert isinstance(before, int) and isinstance(after, int)
                items.append(
                    ChangeItem(name, "raised" if after > before else "lowered", before, after)
                )
            else:
                items.append(ChangeItem(name, "removed", old[name], None))
                items.append(ChangeItem(name, "added", None, new[name]))
    return tuple(items)


def _result(kind: ChangeKind, items: tuple[ChangeItem, ...]) -> ChangeResult:
    if not items:
        return "equal"
    if kind == "data_class":
        return "wider"
    wider = ("raised", "removed") if kind == "budget" else ("added",)
    return "wider" if any(item.change in wider for item in items) else "narrower"


def changed_lines(
    new: EffectiveRunConfiguration, old: EffectiveRunConfiguration | None
) -> tuple[ChangedLine, ...]:
    lines = []
    for kind in get_args(ChangeKind):
        items = _changed(kind, items_of(kind, new), items_of(kind, old) if old is not None else {})
        lines.append(
            ChangedLine(kind, "wider" if old is None else _result(kind, items), items, old is None)
        )
    return tuple(lines)


def render_plan(
    config: EffectiveRunConfiguration,
    previous: EffectiveRunConfiguration | None,
    graph_order: tuple[Address, ...],
    leaves: tuple[str, ...] = (),
    rules_and_hooks: tuple[str, ...] = (),
) -> LaunchPlan:
    known = (
        set(items_of("providers_and_models", previous).values()) if previous is not None else set()
    )
    stages = []
    for address in graph_order:
        stage = config.stable.stages[address]
        provider = stage.provider.ref if stage.provider is not None else None
        new: list[Literal["provider", "model"]] = []
        if provider is not None and provider not in known:
            new.append("provider")
        if stage.model is not None and stage.model not in known:
            new.append("model")
        stages.append(PlanStage(address, stage.kind, provider, stage.model, tuple(new)))
    forecast = config.stable.forecast_hash
    whole = config.hashes.hash
    return LaunchPlan(
        RENDERER_VERSION,
        whole,
        changed_lines(config, previous),
        (),
        tuple(stages),
        leaves,
        (ForecastLine(forecast),) if forecast is not None else (),
        (*rules_and_hooks, "Stage memory disabled")
        if not config.per_run.memory_enabled
        else rules_and_hooks,
        (),
        (HashLine(whole, whole[7:19]),),
    )


def decode_plan(data: bytes) -> LaunchPlan:
    return cast(LaunchPlan, decode_value(LaunchPlan, json.loads(data)))
