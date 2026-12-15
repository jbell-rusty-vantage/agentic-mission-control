"""The canonical catalog configuration sealed at submit and reopened by the worker."""

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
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
from mission_control.domain.agents.subagent_fragments import roster_name
from mission_control.domain.catalog.catalog_items import ToolDefinition, parse_ref
from mission_control.domain.context.window_rules import WindowSettings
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
from mission_control.domain.engine.compiler.manifest_types import (
    DeclaredFact,
    Ref,
    content_type_ref,
)
from mission_control.domain.json_value import JsonValue
from mission_control.domain.sandbox.sandbox_configuration import (
    SandboxConfig,
    sandbox_lines,
    stage_sandbox,
)
from mission_control.domain.sandbox.sandbox_rules import model_route

CONFIG_VERSION = "1.1"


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
    max_bytes: int | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    checks: tuple[Mapping[str, JsonValue], ...] = field(
        default=(), metadata={"canonical_default": True, "omit_default": True}
    )
    candidate_registration: Mapping[str, JsonValue] | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    requires: tuple[Mapping[str, JsonValue], ...] = field(
        default=(), metadata={"canonical_default": True, "omit_default": True}
    )
    array_valued_rows: bool = field(
        default=False, metadata={"canonical_default": True, "omit_default": True}
    )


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
    metering: Mapping[str, str] | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    # The item names the tools its sessions are given (08's `tools`): its pin is compared on them.
    exposed: bool = field(default=False, metadata={"canonical_default": True, "omit_default": True})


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
class ChildProfile:
    name: str
    description: str
    workspace: str
    ref: Ref
    hash: Hash
    instructions: tuple[InstructionSection, ...]
    capabilities: tuple[str, ...]
    # GH-200: the model the profile names when it is not the stage's, pinned in the lock. Absent,
    # the child runs on its caller's model, as every child sealed before it does.
    model: ConfigItem | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )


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
    rubric: ConfigItem | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    window: WindowSettings | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    roster: tuple[ChildProfile, ...] = field(
        default=(), metadata={"canonical_default": True, "omit_default": True}
    )
    max_alive: int | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    max_depth: int = field(default=1, metadata={"canonical_default": True, "omit_default": True})
    memory_handoff: str = field(
        default="own", metadata={"omit_default": True, "canonical_default": True}
    )
    memory_budget: int = field(
        default=1500, metadata={"omit_default": True, "canonical_default": True}
    )
    session_graph: Literal["root", "subgraph"] = field(
        default="root", metadata={"canonical_default": True, "omit_default": True}
    )
    # 10, 7.4: the stage's sandbox (FV-D263: every agent stage sealed from 1.6.55 has one).
    sandbox: SandboxConfig | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    # Old runs keep the original prompt and tool descriptions when replayed or resumed.
    input_guide: Literal["evidence@1"] | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )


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


def uses_row_schema(output: ConfigOutput | HistoricalOutput) -> bool:
    """Collection schemas describe each row. Older seals used array schemas for the whole value."""
    if output.form != "collection":
        return False
    if isinstance(output, ConfigOutput) and output.array_valued_rows:
        return True
    return output.schema is None or output.schema.document.get("type") != "array"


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
    return PlanLines(
        (
            *leaves,
            *sandbox_lines(cfg.sandbox, address),
            *key_lines(cfg, address),
            *roster_lines(cfg, address),
        ),
        tuple(rules),
    )


def key_lines(cfg: EffectiveAgentConfig, address: str) -> tuple[str, ...]:
    """10, 5.8 and 7.4: whatever the sandbox, one sentence for the model's key and one for each
    secret an MCP server's header names; never a value."""
    lines = []
    key = cfg.model.body.get("key")
    if isinstance(key, str):
        lines.append(f"Stage `{address}` uses the key `{key}` for the model `{cfg.model.ref}`.")
    for server in cfg.mcp_servers:
        for name in sorted(set(server.headers.values())):
            lines.append(
                f"Stage `{address}` uses the key `{name}` for the MCP server `{server.ref}`."
            )
    return tuple(lines)


def roster_lines(cfg: EffectiveAgentConfig, address: str) -> tuple[str, ...]:
    """GH-200: one sentence for each subagent of the roster, its model and what its model is
    called with; a key or host the stage's own model does not use is named as added."""
    lines = []
    stage_route = model_route(cfg.model.body)
    for child in cfg.roster:
        model = child.model or cfg.model
        head = f"Stage `{address}`'s subagent `{child.name}` (`{child.ref}`) runs on `{model.ref}`"
        key, host = model_route(model.body)
        if child.model is None:
            lines.append(f"{head}, the stage's model.")
        elif key is None:
            lines.append(f"{head}, which uses no key.")
        elif (key, host) == stage_route:
            lines.append(f"{head}, with the stage model's key `{key}` at `{host}`.")
        else:
            lines.append(f"{head} and adds the key `{key}`, sent to `{host}`.")
    return tuple(lines)


class LockedItems:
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
    pinned: LockedItems, caps: EffectiveValue | None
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
                        cast(Mapping[str, str] | None, c.body.get("metering")),
                        exposed="tools" in c.body,
                    )
                )
            else:
                raise ConfigDefect("kind", c.ref)
    return tuple(skills), tuple(servers)


def _hooks(pinned: LockedItems, hk: EffectiveValue | None) -> tuple[ConfigHook, ...]:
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


def _roster(
    pinned: LockedItems,
    env: Mapping[str, EffectiveValue],
    model: CatalogItem,
    provider: str,
) -> tuple[ChildProfile, ...]:
    """The declared roster (FV-D65). A profile may name its own model when it is pinned in the
    lock (GH-200): its key and host are sealed with the stage (`secret_names`, `hosts_of`) and
    shown in the plan (`roster_lines`), and compile judges them as it judges the stage's model.
    Wider is a capability the stage lacks, another provider, or, under a declared
    `subagents.same_model` policy, any model but the stage's."""
    selected = env.get("roster")
    if not selected:
        return ()
    profiles = []
    available = {
        pinned.item(value).ref
        for value in cast(
            Sequence[object], env["capabilities"].value if "capabilities" in env else ()
        )
    }
    same_model = "same_model" in env and env["same_model"].value is True
    for entry in cast(Sequence[Mapping[str, object]], selected.value):
        item = pinned.item(entry["use"], "agent_profile")
        settings = cast(Mapping[str, object], item.body.get("settings", {}))
        requested = tuple(
            pinned.item(ref).ref for ref in cast(Sequence[object], settings.get("capabilities", ()))
        )
        own = pinned.item(settings["model"], "model") if "model" in settings else None
        if own is not None and own.ref == model.ref:
            own = None
        if (
            not set(requested) <= available
            or (own is not None and same_model)
            or (
                "provider" in settings
                and pinned.item(settings["provider"]).ref.partition("@")[0] != provider
            )
        ):
            raise ConfigDefect("subagent_wider", item.ref)
        # Profile hooks and nested rosters require an independently sealed child tree.
        if (
            set(settings) - {"model", "provider", "capabilities"}
            or entry.get("workspace", "shared") != "shared"
        ):
            raise ConfigDefect("subagent_configuration", item.ref)
        instructions = []
        for ref in cast(Sequence[str], item.body.get("instructions", ())):
            part = pinned.item(ref, "instruction_part")
            instructions.append(
                InstructionSection(
                    "instruction_part",
                    part.ref,
                    part.hash,
                    cast(str, part.body["text"]),
                    "agent_profile",
                )
            )
        profiles.append(
            ChildProfile(
                roster_name(entry),
                str(entry.get("description", "")),
                "shared",
                item.ref,
                item.hash,
                tuple(instructions),
                requested,
                ConfigItem(own.ref, own.hash, cast(Mapping[str, JsonValue], own.body))
                if own is not None
                else None,
            )
        )
    return tuple(profiles)


def build_agent_config(
    stage: GraphStage, lock: Lock, items: Mapping[Ref, CatalogItem]
) -> EffectiveAgentConfig:
    pinned = LockedItems(lock, items)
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
    session_graph: Literal["root", "subgraph"] = "root"
    if "harness_profile" in fields:
        harness = pinned.item(fields["harness_profile"], "harness_profile")
        profiles.append(ProfileUse("harness_profile", harness.ref, harness.hash))
        session_graph = cast(Literal["root", "subgraph"], harness.body.get("session_graph", "root"))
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
    outputs = build_output_contracts(stage, pinned)
    rubric = pinned.item(fields["rubric"], "rubric") if fields.get("role") == "judge" else None
    settings = fields.get("context")
    window = None
    if isinstance(settings, dict):
        window = WindowSettings(
            cast(int, settings.get("working_window", 200_000)),
            cast(Literal["compact", "relay"], settings.get("mode", "compact")),
            cast(int, settings.get("offload_size", 20_000)),
        )
    memory = cast(Mapping[str, object], fields.get("memory", {}))
    budget = (
        cast(Mapping[str, object], settings.get("budget", {})) if isinstance(settings, dict) else {}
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
        ConfigItem(rubric.ref, rubric.hash, cast(Mapping[str, JsonValue], rubric.body))
        if rubric
        else None,
        window,
        _roster(pinned, env, model, provider),
        cast(int, env["max_alive"].value) if "max_alive" in env else None,
        cast(int, env["max_depth"].value) if "max_depth" in env else 1,
        memory_handoff=str(memory.get("handoff", "own")),
        session_graph=session_graph,
        memory_budget=cast(int, budget.get("memory", 1500)),
        sandbox=stage_sandbox(env),
        # A simple inline task parameter needs no document navigation instructions.
        input_guide="evidence@1"
        if provider == "provider:deep_agents"
        and any(
            b.needs or {"file", "both", "reference"}.intersection(b.placements)
            for b in stage.bindings
        )
        else None,
    )


def build_output_contracts(stage: GraphStage, pinned: LockedItems) -> tuple[ConfigOutput, ...]:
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
        checks = []
        for check in out.checks:
            item = pinned.item(check.use, "check")
            if item.hash != check.hash:
                raise ConfigDefect("hash", item.ref)
            checks.append(
                {
                    "ref": item.ref,
                    "hash": item.hash,
                    "runner": item.body.get("runner"),
                    "severity": check.severity,
                    "params": check.params,
                }
            )
        registration = None
        if out.profile is not None:
            profile = pinned.item(out.profile, "contract_profile")
            registration = profile.body.get("candidate_registration")
            if registration is not None and out.content_type:
                card = pinned.item(content_type_ref(out.content_type), "content_type")
                registration = {
                    **dict(cast(Mapping[str, JsonValue], registration)),
                    "content_type": out.content_type,
                    "card_hash": card.hash,
                    "required_facets": card.body["requiredFacets"],
                }
        outputs.append(
            ConfigOutput(
                out.name,
                out.form,
                out.media_type,
                out.required,
                out.standard,
                schema,
                tuple(out.facts),
                out.max_bytes,
                tuple(cast(Mapping[str, JsonValue], check) for check in checks),
                cast(Mapping[str, JsonValue] | None, registration),
                tuple(cast(Mapping[str, JsonValue], rule) for rule in out.requires),
                array_valued_rows=out.array_valued_rows,
            )
        )
    return tuple(outputs)


def child_configuration(
    parent: EffectiveAgentConfig, profile: ChildProfile
) -> EffectiveAgentConfig:
    return replace(
        parent,
        model=profile.model or parent.model,
        instruction_sections=profile.instructions,
        roster=(),
        outputs=(),
        role="worker",
        rubric=None,
        # Restrictive harness limits follow the child. A feature that adds tools
        # (for example todo_list) requires its own grant and must not leak down.
        features=tuple(
            feature
            for feature in parent.features
            if feature.key in {"model_call_limit", "tool_call_limit"}
        ),
        skills=tuple(skill for skill in parent.skills if skill.ref in profile.capabilities),
        mcp_servers=tuple(
            server for server in parent.mcp_servers if server.ref in profile.capabilities
        ),
    )
