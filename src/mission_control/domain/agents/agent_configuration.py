"""The canonical catalog configuration sealed at submit and reopened by the worker."""

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, cast
from urllib.parse import urlsplit

from mission_control.domain.agents.agent_fragments import DEFAULT_MIN_AGE_HOURS, DEFAULT_ROLE, Role
from mission_control.domain.agents.lifecycle_events import (
    DEFAULT_HOOK_SECONDS,
    HookAction,
    LifecycleEvent,
)
from mission_control.domain.agents.provider_features import PROVIDER_FEATURES, middleware_name
from mission_control.domain.agents.remote_definitions import read_lock_definitions
from mission_control.domain.catalog.catalog_items import ToolDefinition, parse_ref
from mission_control.domain.engine.canonical_json import (
    Hash,
    decode_value,
    encode_value,
    hash_bytes,
    write_canonical,
)
from mission_control.domain.engine.compiler.compile_types import (
    CatalogItem,
    EffectiveValue,
    GraphStage,
    Layer,
    Lock,
)
from mission_control.domain.engine.compiler.manifest_types import DeclaredFact, Ref
from mission_control.domain.json_value import JsonValue

CONFIG_VERSION = "1.0"


@dataclass(frozen=True)
class ConfigItem:
    ref: Ref
    hash: Hash
    body: Mapping[str, JsonValue]

    @property
    def document(self) -> Mapping[str, JsonValue]:
        return cast(Mapping[str, JsonValue], self.body["document"])


@dataclass(frozen=True)
class ConfigOutput:
    name: str
    form: str
    media_type: str | None
    required: bool
    standard: bool
    schema: ConfigItem | None
    facts: tuple[DeclaredFact, ...]


@dataclass(frozen=True)
class InstructionSection:
    source: Literal["instruction_part", "stage"]
    ref: Ref | None
    hash: Hash
    text: str
    set_by: Layer


@dataclass(frozen=True)
class ConfigSkill:
    ref: Ref
    hash: Hash
    name: str
    files: Mapping[str, str]
    set_by: Layer


@dataclass(frozen=True)
class ConfigMcpServer:
    ref: Ref
    hash: Hash
    name: str
    url: str
    headers: Mapping[str, str]
    tools: tuple[str, ...]
    definitions: tuple[ToolDefinition, ...]
    definitions_hash: Hash
    set_by: Layer


@dataclass(frozen=True)
class ConfigHook:
    ref: Ref
    hash: Hash
    on: LifecycleEvent
    match: str | None
    action: HookAction
    reason: str | None
    patch: Mapping[str, JsonValue] | None
    time_bound_seconds: int
    required: bool
    set_by: Layer


@dataclass(frozen=True)
class ConfigFeature:
    key: str
    params: Mapping[str, JsonValue]
    name: str


@dataclass(frozen=True)
class ProfileUse:
    layer: Layer
    ref: Ref
    hash: Hash


@dataclass(frozen=True)
class EffectiveAgentConfig:
    version: str
    provider: str
    model: ConfigItem
    role: Role
    instruction_sections: tuple[InstructionSection, ...]
    skills: tuple[ConfigSkill, ...]
    mcp_servers: tuple[ConfigMcpServer, ...]
    hooks: tuple[ConfigHook, ...]
    features: tuple[ConfigFeature, ...]
    outputs: tuple[ConfigOutput, ...]
    profiles: tuple[ProfileUse, ...]
    set_by: Mapping[str, Layer]
    dropped: Mapping[str, tuple[str, ...]]


class ConfigDefect(Exception):
    def __init__(self, reason: str, ref: str | None = None) -> None:
        super().__init__(reason, ref)
        self.reason, self.ref = reason, ref


class ConfigInvalid(ValueError):
    def __init__(self, reason: Literal["not_json", "shape", "version"]) -> None:
        super().__init__(reason)
        self.reason = reason


def encode_agent_config(cfg: EffectiveAgentConfig) -> bytes:
    return write_canonical(encode_value(cfg))


def _invalid_number(token: str) -> None:
    raise ValueError(f"{token} is not a JSON number")


def _read_json(data: bytes) -> tuple[object, bytes]:
    try:
        doc = json.loads(data, parse_constant=_invalid_number)
        return doc, write_canonical(doc)
    except (ValueError, RecursionError) as error:
        raise ConfigInvalid("not_json") from error


def _parse_versioned(doc: object) -> EffectiveAgentConfig:
    version = doc.get("version") if isinstance(doc, dict) else None
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]+\.[0-9]+", version):
        raise ConfigInvalid("shape")
    if version.split(".")[0] != CONFIG_VERSION.split(".", maxsplit=1)[0]:
        raise ConfigInvalid("version")
    try:
        return cast(
            EffectiveAgentConfig, decode_value(EffectiveAgentConfig, doc, ignore_extra=True)
        )
    except (TypeError, ValueError, KeyError) as error:
        raise ConfigInvalid("shape") from error


def parse_agent_config(data: bytes) -> EffectiveAgentConfig:
    doc, _ = _read_json(data)
    return _parse_versioned(doc)


@dataclass(frozen=True)
class HistoricalItem:
    """An exact reference and body as sealed before catalog hashes joined the format."""

    ref: Ref
    body: Mapping[str, JsonValue]

    @property
    def document(self) -> Mapping[str, JsonValue]:
        return self.body


@dataclass(frozen=True)
class HistoricalOutput:
    name: str
    form: str
    media_type: str | None
    required: bool
    standard: bool
    schema: HistoricalItem | None
    facts: tuple[DeclaredFact, ...]


@dataclass(frozen=True)
class HistoricalStageConfiguration:
    """The original four-field stage seal. Its canonical hash remains the session's identity."""

    provider: str
    model: HistoricalItem
    instruction: str
    outputs: tuple[HistoricalOutput, ...]


type WorkerConfiguration = EffectiveAgentConfig | HistoricalStageConfiguration


def parse_worker_configuration(data: bytes) -> WorkerConfiguration:
    doc, canonical = _read_json(data)
    if not isinstance(doc, dict) or set(doc) != {"provider", "model", "instruction", "outputs"}:
        return _parse_versioned(doc)
    try:
        cfg = cast(HistoricalStageConfiguration, decode_value(HistoricalStageConfiguration, doc))
    except (TypeError, ValueError, KeyError) as error:
        raise ConfigInvalid("shape") from error
    refs = [(cfg.model.ref, "model"), *((o.schema.ref, "schema") for o in cfg.outputs if o.schema)]
    for ref, kind in refs:
        parts = parse_ref(ref)
        if parts is None or parts.moving or parts.kind != kind:
            raise ConfigInvalid("shape")
    if not re.fullmatch(r"provider:[a-z0-9][a-z0-9_-]*", cfg.provider):
        raise ConfigInvalid("shape")
    if data != canonical:
        raise ConfigInvalid("shape")
    return cfg


def standing_text(cfg: WorkerConfiguration) -> str:
    if isinstance(cfg, HistoricalStageConfiguration):
        return cfg.instruction
    return "\n\n".join(section.text for section in cfg.instruction_sections)


@dataclass(frozen=True)
class PlanLines:
    leaves: tuple[str, ...]
    rules_and_hooks: tuple[str, ...]


def follows_lines(follows: Sequence[Mapping[str, JsonValue]]) -> tuple[str, ...]:
    return tuple(
        f"The workflow follows `{follow['item']}`: a recurrence takes its newest admitted version "
        f"once it is {follow.get('min_age_hours', DEFAULT_MIN_AGE_HOURS)} hours old."
        for follow in follows
    )


def plan_lines(cfg: EffectiveAgentConfig, address: str) -> PlanLines:
    leaves = tuple(
        f"Stage `{address}` calls the MCP server `{server.ref}` "
        f"at `{urlsplit(server.url).hostname}`: "
        "tool calls and their arguments are sent there."
        for server in cfg.mcp_servers
    )
    rules = []
    for hook in cfg.hooks:
        action = {
            "refuse": f"refuses: {hook.reason}",
            "observe": "observes.",
            "rewrite": "rewrites the call.",
        }[hook.action]
        match = f"matching `{hook.match}`, " if hook.match is not None else ""
        rules.append(f"Stage `{address}`: the hook `{hook.ref}` at `{hook.on}` {match}{action}")
    rules.extend(
        f"Stage `{address}` drops the hook `{ref}` that a profile attaches."
        for ref in cfg.dropped.get("hooks", ())
    )
    return PlanLines(leaves, tuple(rules))


class _LockedItems:
    def __init__(self, lock: Lock, items: Mapping[Ref, CatalogItem]) -> None:
        self.lock = lock
        self.items = items
        self.exact = {entry.exact: entry for entry in lock.entries.values()}

    def item(self, written: object, kind: str | None = None) -> CatalogItem:
        if not isinstance(written, str):
            raise ConfigDefect("body")
        ref = Ref(written)
        entry = self.lock.entries.get(ref) or self.exact.get(ref)
        if entry is None:
            raise ConfigDefect("not_in_lock", ref)
        found = self.items.get(entry.exact)
        if found is None:
            raise ConfigDefect("item_missing", entry.exact)
        if found.ref != entry.exact:
            raise ConfigDefect("item_missing", entry.exact)
        if found.hash != entry.hash:
            raise ConfigDefect("hash", found.ref)
        if kind and found.ref.partition(":")[0] != kind:
            raise ConfigDefect("kind", found.ref)
        return found


def _capabilities(
    pinned: _LockedItems, caps: EffectiveValue | None
) -> tuple[tuple[ConfigSkill, ...], tuple[ConfigMcpServer, ...]]:
    skills = []
    servers = []
    if caps:
        for cap in cast(Sequence[str], caps.value):
            c = pinned.item(cap)
            kind, _, name = c.ref.partition("@")[0].partition(":")
            if kind == "skill":
                skills.append(
                    ConfigSkill(
                        c.ref, c.hash, name, cast(Mapping[str, str], c.body["files"]), caps.set_by
                    )
                )
            elif kind == "mcp_server":
                pin = cast(Mapping[str, JsonValue] | None, pinned.exact[c.ref].tool_definitions)
                if pin is None:
                    raise ConfigDefect("definitions", c.ref)
                try:
                    definitions = read_lock_definitions(pin)
                except ValueError as error:
                    raise ConfigDefect("definitions", c.ref) from error
                names = cast(Sequence[str], c.body.get("tools", [d.name for d in definitions]))
                servers.append(
                    ConfigMcpServer(
                        c.ref,
                        c.hash,
                        name,
                        cast(str, c.body["url"]),
                        cast(Mapping[str, str], c.body.get("headers", {})),
                        tuple(sorted(names)),
                        definitions,
                        cast(Hash, pin["hash"]),
                        caps.set_by,
                    )
                )
            else:
                raise ConfigDefect("kind", c.ref)
    return tuple(skills), tuple(servers)


def _hooks(pinned: _LockedItems, hk: EffectiveValue | None) -> tuple[ConfigHook, ...]:
    hooks = []
    if hk:
        for attach in cast(Sequence[Mapping[str, object]], hk.value):
            h = pinned.item(attach["use"], "hook")
            hooks.append(
                ConfigHook(
                    h.ref,
                    h.hash,
                    cast(LifecycleEvent, attach["on"]),
                    cast(str | None, attach.get("match")),
                    cast(HookAction, h.body["action"]),
                    cast(str | None, h.body.get("reason")),
                    cast(Mapping[str, JsonValue] | None, h.body.get("patch")),
                    cast(int, h.body.get("time_bound_seconds", DEFAULT_HOOK_SECONDS)),
                    cast(bool, attach.get("required", True)),
                    hk.set_by,
                )
            )
    return tuple(hooks)


def build_agent_config(
    stage: GraphStage, lock: Lock, items: Mapping[Ref, CatalogItem]
) -> EffectiveAgentConfig:
    pinned = _LockedItems(lock, items)
    env = stage.environment.values
    if "provider" not in env or "model" not in env:
        raise ConfigDefect("body")
    provider = pinned.item(env["provider"].value, "provider").ref.partition("@")[0]
    model = pinned.item(env["model"].value, "model")
    sections = []
    profiles = []
    features = []
    fields = stage.kind_fields
    if "agent_profile" in fields:
        agent = pinned.item(fields["agent_profile"], "agent_profile")
        profiles.append(ProfileUse("agent_profile", agent.ref, agent.hash))
        for ref in cast(Sequence[str], agent.body.get("instructions", ())):
            part = pinned.item(ref, "instruction_part")
            sections.append(
                InstructionSection(
                    "instruction_part",
                    part.ref,
                    part.hash,
                    cast(str, part.body["text"]),
                    "agent_profile",
                )
            )
    instruction = fields.get("instruction")
    if isinstance(instruction, str) and instruction:
        sections.append(
            InstructionSection(
                "stage", None, hash_bytes(instruction.encode()), instruction, "stage"
            )
        )
    if "harness_profile" in fields:
        harness = pinned.item(fields["harness_profile"], "harness_profile")
        profiles.append(ProfileUse("harness_profile", harness.ref, harness.hash))
        for feature in cast(Sequence[Mapping[str, object]], harness.body.get("features", ())):
            key = cast(str, feature["key"])
            params = cast(Mapping[str, JsonValue], feature.get("params", {}))
            try:
                spec = PROVIDER_FEATURES[provider.partition(":")[2]][key]
            except KeyError as error:
                raise ConfigDefect("body", harness.ref) from error
            features.append(ConfigFeature(key, params, middleware_name(spec, params)))
    skills, servers = _capabilities(pinned, env.get("capabilities"))
    hooks = _hooks(pinned, env.get("hooks"))
    outputs = []
    for out in stage.outputs:
        schema = None
        if out.schema:
            catalog_schema = pinned.item(out.schema.ref, "schema")
            if out.schema.hash != catalog_schema.hash:
                raise ConfigDefect("hash", catalog_schema.ref)
            schema = ConfigItem(
                catalog_schema.ref,
                catalog_schema.hash,
                {"document": cast(dict[str, JsonValue], out.schema.document)},
            )
        outputs.append(
            ConfigOutput(
                out.name,
                out.form,
                out.media_type,
                out.required,
                out.standard,
                schema,
                tuple(out.facts),
            )
        )
    return EffectiveAgentConfig(
        CONFIG_VERSION,
        provider,
        ConfigItem(model.ref, model.hash, cast(Mapping[str, JsonValue], model.body)),
        cast(Role, fields.get("role", DEFAULT_ROLE)),
        tuple(sections),
        skills,
        servers,
        hooks,
        tuple(features),
        tuple(outputs),
        tuple(profiles),
        {k: v.set_by for k, v in env.items()},
        {k: tuple(v.dropped) for k, v in env.items() if v.dropped},
    )
