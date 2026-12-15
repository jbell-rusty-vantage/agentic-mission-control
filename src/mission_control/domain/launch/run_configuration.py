"""Seal the effective configuration from the checked graph and the supplied values (04, A2)."""

from __future__ import annotations

import base64
import json
from collections.abc import Mapping
from typing import Literal, Protocol, cast

from mission_control.domain.engine.canonical_json import (
    Hash,
    decode_value,
    encode_value,
    hash_canonical,
    write_canonical,
)
from mission_control.domain.engine.compiler.compile_types import Address, GraphIR, GraphStage, Lock
from mission_control.domain.engine.compiler.manifest_types import Ref
from mission_control.domain.engine.scheduler.state import RunId
from mission_control.domain.engine.sealed_plan import InputRef
from mission_control.domain.launch.launch_types import (
    CONFIGURATION_VERSION,
    ConfigurationHashes,
    EffectiveRunConfiguration,
    LaunchSettings,
    PerRunPart,
    ProviderPin,
    SealedEngineValues,
    StablePart,
    StageSeal,
    Versions,
    WorkflowId,
)
from mission_control.domain.surface.edge_types import JsonValue


class Submission(Protocol):
    """The sealed fields supplied by 03's prepare_submission (MCB-10)."""

    @property
    def workflow_id(self) -> WorkflowId: ...
    @property
    def manifest_hash(self) -> Hash: ...
    @property
    def graph(self) -> GraphIR: ...
    @property
    def lock(self) -> Lock: ...
    @property
    def forecast_hash(self) -> Hash | None: ...


def canonical_bytes(value: object) -> bytes:
    return write_canonical(encode_value(value))


hash_of = hash_canonical


def _exact_ref(stage: GraphStage, name: str) -> Ref:
    value = stage.environment.values[name].value
    if not isinstance(value, str) or "@" not in value or value.endswith("@latest"):
        raise ValueError(f"{stage.address}: expected exact {name} reference")
    return Ref(value)


def check_inputs(
    declared: Mapping[str, bool], given: Mapping[str, JsonValue]
) -> tuple[tuple[Literal["missing", "unknown"], str], ...]:
    issues: list[tuple[Literal["missing", "unknown"], str]] = []
    for name in sorted(declared.keys() | given.keys()):
        if name not in declared:
            issues.append(("unknown", name))
        elif declared[name] and name not in given:
            issues.append(("missing", name))
    return tuple(issues)


def input_bytes(value: JsonValue, *, media_type: str | None = None) -> tuple[bytes, str]:
    """Decode a typed file envelope only for a file with an explicit media contract."""
    if media_type is not None:
        if isinstance(value, str) and media_type.lower().startswith("text/"):
            return value.encode(), media_type
        if not isinstance(value, dict) or set(value) != {"base64"}:
            raise ValueError("expected a base64 file")
        encoded = value["base64"]
        if not isinstance(encoded, str):
            raise ValueError("expected a base64 string")
        data = base64.b64decode(encoded, validate=True)
        if base64.b64encode(data).decode() != encoded:
            raise ValueError("noncanonical base64")
        if media_type.lower().startswith("text/"):
            data.decode()
        return data, media_type
    if isinstance(value, str):
        return value.encode("utf-8"), "text/plain; charset=utf-8"
    return canonical_bytes(value), "application/json"


def build_configuration(
    submission: Submission,
    run_id: RunId,
    compile_product_hash: Hash,
    stage_hashes: Mapping[Address, Hash],
    inputs: tuple[InputRef, ...],
    date: str,
    settings: LaunchSettings,
    memory_enabled: bool = True,
    secrets: tuple[str, ...] = (),
    hosts: tuple[str, ...] = (),
) -> EffectiveRunConfiguration:
    graph = submission.graph
    stages: dict[Address, StageSeal] = {}
    pins: dict[str, str] = {}
    for address in graph.order:
        stage = graph.stages[address]
        setters = {name: setting.set_by for name, setting in stage.environment.values.items()}
        if stage.kind == "agent":
            ref = _exact_ref(stage, "provider")
            key, pin = ref.rsplit("@", 1)
            pins[key] = pin
            stages[address] = StageSeal(
                stage.kind,
                ProviderPin(ref, pin),
                _exact_ref(stage, "model"),
                stage_hashes[address],
                setters,
            )
        else:
            stages[address] = StageSeal(stage.kind, None, None, stage_hashes.get(address), setters)
    stable = StablePart(
        submission.workflow_id,
        submission.manifest_hash,
        submission.lock.hash,
        graph.hash,
        compile_product_hash,
        submission.forecast_hash,
        stages,
        graph.ceilings,
        graph.fail_fast,
        None,
        settings.scheduler,
        {p.target: p.pin for e in graph.exports for p in e.publish} or None,
        tuple(sorted(set(secrets))),
        tuple(sorted(set(hosts))),
    )
    per_run = PerRunPart(
        run_id,
        tuple(sorted(inputs, key=lambda item: item.name)),
        date,
        SealedEngineValues(200, 180, 300, 100, "by_address"),
        Versions(settings.release, settings.contract_version, pins),
        memory_enabled,
    )
    stable_hash, per_run_hash = hash_of(stable), hash_of(per_run)
    whole = hash_of(
        {"version": CONFIGURATION_VERSION, "stable_hash": stable_hash, "per_run_hash": per_run_hash}
    )
    return EffectiveRunConfiguration(
        CONFIGURATION_VERSION,
        stable,
        per_run,
        ConfigurationHashes(stable_hash, per_run_hash, whole),
    )


def decode_configuration(data: bytes) -> EffectiveRunConfiguration:
    return cast(
        EffectiveRunConfiguration,
        decode_value(EffectiveRunConfiguration, json.loads(data), ignore_extra=True),
    )
