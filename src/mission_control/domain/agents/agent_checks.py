"""Compile-time checks of agent capabilities, hooks, roles and follows."""

from collections.abc import Mapping, Sequence
from typing import ClassVar, Literal

from mission_control.domain.agents.agent_fragments import (
    BUILT_ROLES,
    DEFAULT_ROLE,
    OWNER,
    HooksSetting,
    world_item,
)
from mission_control.domain.agents.lifecycle_events import LIFECYCLE_EVENTS, SUBJECT, cell_key
from mission_control.domain.agents.subagent_fragments import SAME_MODEL, roster_source
from mission_control.domain.catalog.catalog_items import CAPABILITY_KINDS
from mission_control.domain.engine.compiler.compile_types import (
    CodeEntry,
    CompileWorld,
    ProviderCells,
    ResolvedGraph,
    ResolvedStage,
)
from mission_control.domain.engine.compiler.contracts.contract_resolver import read_cell
from mission_control.domain.engine.compiler.findings import DraftFinding, Remedy
from mission_control.domain.engine.compiler.manifest_pointer import join
from mission_control.domain.engine.compiler.manifest_types import JsonPointer, Ref
from mission_control.domain.engine.compiler.stage_cells import judge_cell, setting_source

AGENT_CODES = (
    CodeEntry(
        "MODEL_TOOL_CALLING_ABSENT",
        "refusal",
        OWNER,
        (),
        "fixable",
        False,
        "The selected model declares tool calling absent. A provider's MCP support cannot "
        "enable a tool call on that model.",
        "Select a model with tool calling for this stage and check the workflow again.",
    ),
    CodeEntry(
        "HOOK_INVALID",
        "refusal",
        OWNER,
        ("event_not_declared", "match_not_allowed", "emit_not_built", "no_session"),
        "fixable",
        False,
        "A hook is attached at an event its item declares, on a stage that opens "
        "a session; a signal from a hook is not built yet.",
        "Correct the attachment.",
    ),
    CodeEntry(
        "HOOK_EVENT_ABSENT",
        "refusal",
        OWNER,
        (),
        "fixable",
        False,
        "`<cell>` is `absent`, or is not in the provider's row, at its pin.",
        "Attach the hook at another event, mark it `required: false`, or choose another provider.",
    ),
    CodeEntry(
        "HOOK_CANNOT_REFUSE",
        "refusal",
        OWNER,
        (),
        "fixable",
        False,
        "The hook `<use>` refuses or rewrites, and `<cell>`'s route is not `enforce`.",
        "Use a hook that observes, or another event or provider.",
    ),
    CodeEntry(
        "FOLLOW_INVALID",
        "refusal",
        OWNER,
        ("not_moving", "kind", "twice", "not_used"),
        "fixable",
        False,
        "A workflow follows a skill, an MCP server or a plugin it uses, by its moving name "
        "(FV-D115).",
        "Correct `follows`.",
    ),
    CodeEntry(
        "ROLE_NOT_BUILT",
        "refusal",
        OWNER,
        ("judge", "condense"),
        "needs_person",
        False,
        "A judge's and a condense stage's run time arrive with their own steps.",
        "Use `worker`, or wait for that step.",
    ),
    CodeEntry(
        "FEATURE_NOT_FOR_PROVIDER",
        "refusal",
        OWNER,
        (),
        "fixable",
        False,
        "A provider feature belongs to one provider.",
        "Name a harness profile of the stage's provider.",
    ),
)
_ENTRIES = {entry.code: entry for entry in AGENT_CODES}
_CELL_CODES = ("GUARANTEE_ABSENT", "CELL_NOT_QUALIFIED", "CELL_NOT_STABLE", "EXPERIENCE_MISSING")


def _finding(
    code: str, reason: str | None, where: JsonPointer, what: str, **fields: str
) -> DraftFinding:
    entry = _ENTRIES[code]
    why = entry.meaning
    for key, value in fields.items():
        why = why.replace(f"<{key}>", value)
    return DraftFinding(code, reason, where, what, why, Remedy(entry.what_to_change))


def _effective(stage: ResolvedStage, field: str) -> Sequence[object]:
    setting = stage.environment.values.get(field)
    return setting.value if setting and isinstance(setting.value, (tuple, list)) else ()


class AgentCheck:
    owner = OWNER

    def lookup_keys(self, document: Mapping[str, object], world: CompileWorld) -> Sequence[str]:
        return ()


class CapabilitiesPerProvider(AgentCheck):
    name = "capabilities_per_provider"
    phase: ClassVar[Literal["cells"]] = "cells"
    codes = (*_CELL_CODES, "MODEL_TOOL_CALLING_ABSENT")

    def run(
        self, stage: ResolvedStage, cells: ProviderCells, where: JsonPointer, world: CompileWorld
    ) -> Sequence[DraftFinding]:
        requirements = {
            "skill": (("skills",), "be given the skill"),
            "mcp_server": (("mcp_servers", "remote_mcp_comparison"), "call the MCP server"),
            "plugin": (("plugins",), "load the plugin"),
        }
        needs: dict[str, str] = {}
        for ref in _effective(stage, "capabilities"):
            requirement = requirements.get(str(ref).partition(":")[0])
            if requirement:
                names, need = requirement
                for name in names:
                    needs.setdefault(name, f"{need} `{ref}`")
        findings = _judge(stage, cells, where, needs)
        model = stage.environment.values.get("model")
        if "mcp_servers" in needs and model and isinstance(model.value, str):
            item = world_item(world, Ref(model.value))
            features = item.body.get("features") if item else None
            if isinstance(features, Mapping) and features.get("tool_calling") == "absent":
                pointer, layer = setting_source(stage, "model")
                findings.append(
                    _finding(
                        "MODEL_TOOL_CALLING_ABSENT",
                        None,
                        pointer,
                        f"Stage `{stage.decl.key}` must {needs['mcp_servers']}. "
                        f"The model from {layer}, `{model.value}`, cannot call tools.",
                    )
                )
        return findings


def _judge(
    stage: ResolvedStage, cells: ProviderCells, where: JsonPointer, needs: Mapping[str, str]
) -> list[DraftFinding]:
    findings = []
    for key, need in needs.items():
        finding = judge_cell(
            read_cell(cells, key), where, stage.address, cells.provider, need, stage.where
        )
        if finding:
            findings.append(finding)
    return findings


class HooksPerProvider(AgentCheck):
    name = "hooks_per_provider"
    phase: ClassVar[Literal["cells"]] = "cells"
    codes = ("HOOK_INVALID", "HOOK_EVENT_ABSENT", "HOOK_CANNOT_REFUSE", *_CELL_CODES)

    def lookup_keys(self, document: Mapping[str, object], world: CompileWorld) -> Sequence[str]:
        return tuple(
            f"{provider}/{cell_key(event)}"
            for provider, row in world.provider_table.cells.items()
            if row
            for event in LIFECYCLE_EVENTS
        )

    def run(
        self, stage: ResolvedStage, cells: ProviderCells, where: JsonPointer, world: CompileWorld
    ) -> Sequence[DraftFinding]:
        provider = cells.provider.partition("@")[0]
        own = stage.decl.kind_fields.get("hooks")
        own_entries = own if isinstance(own, list) else []
        surviving, _ = HooksSetting().merge((), (), own_entries)
        own_ids = {id(entry) for entry in surviving}
        own_indices = [i for i, entry in enumerate(own_entries) if id(entry) in own_ids]

        findings = []
        hooks = _effective(stage, "hooks")
        needs: dict[str, str] = {}
        inherited_count = len(hooks) - len(own_indices)
        for index, attachment in enumerate(hooks):
            if not isinstance(attachment, Mapping):
                continue
            use, event = attachment.get("use"), attachment.get("on")
            if not isinstance(use, str) or event not in LIFECYCLE_EVENTS:
                continue
            item = world_item(world, Ref(use))
            if item is None:
                continue
            pointer = stage.where
            if index >= inherited_count:
                pointer = join(pointer, "hooks", str(own_indices[index - inherited_count]))
            events = item.body.get("events")
            reasons = (
                (not isinstance(events, list) or event not in events, "event_not_declared"),
                ("match" in attachment and SUBJECT[event] is None, "match_not_allowed"),
                ("emit" in attachment, "emit_not_built"),
            )
            for invalid, reason in reasons:
                if invalid:
                    findings.append(
                        _finding(
                            "HOOK_INVALID",
                            reason,
                            pointer,
                            f"The hook `{use}` cannot be attached here: `{reason}`.",
                        )
                    )
            key = cell_key(event)
            cell = cells.cells.get(key)
            if cell is None or cell.level == "absent":
                if attachment.get("required", True):
                    findings.append(
                        _finding(
                            "HOOK_EVENT_ABSENT",
                            None,
                            pointer,
                            f"Provider `{provider}` has no lifecycle event `{event}`.",
                            cell=key,
                        )
                    )
                continue
            needs[key] = f"run a hook at `{event}`"
            if item.body.get("action") in ("refuse", "rewrite"):
                if world.lookups.get(self.name, {}).get(f"{provider}/{key}") != "enforce":
                    findings.append(
                        _finding(
                            "HOOK_CANNOT_REFUSE",
                            None,
                            pointer,
                            f"Provider `{provider}` can only observe at `{event}`.",
                            use=use,
                            cell=key,
                        )
                    )
                needs["hook_fail_closed"] = "refuse when a hook fails"
        if hooks:
            needs["hook_sources_shut"] = "run only the hooks Mission Control attached"
        return findings + _judge(stage, cells, where, needs)


class FollowsLimits(AgentCheck):
    name = "follows_limits"
    phase: ClassVar[Literal["compile"]] = "compile"
    codes = ("FOLLOW_INVALID",)

    def run(self, graph: ResolvedGraph, world: CompileWorld) -> Sequence[DraftFinding]:
        follows = graph.workflow_fields.get("follows")
        if not isinstance(follows, list):
            return ()
        used = {
            ref
            for stage in graph.stages.values()
            for ref in _effective(stage, "capabilities")
            if isinstance(ref, str)
        }
        seen: set[str] = set()
        findings = []
        for index, entry in enumerate(follows):
            if not isinstance(entry, Mapping) or not isinstance(ref := entry.get("item"), str):
                continue
            for invalid, reason in (
                (not ref.endswith("@latest"), "not_moving"),
                (ref.partition(":")[0] not in CAPABILITY_KINDS, "kind"),
                (ref in seen, "twice"),
                (ref not in used, "not_used"),
            ):
                if invalid:
                    findings.append(
                        _finding(
                            "FOLLOW_INVALID",
                            reason,
                            join("/workflow/follows", str(index), "item"),
                            f"The workflow cannot follow `{ref}`: `{reason}`.",
                        )
                    )
            seen.add(ref)
        return findings


class AgentStageRules(AgentCheck):
    name = "agent_stage_rules"
    phase: ClassVar[Literal["compile"]] = "compile"
    codes = ("ROLE_NOT_BUILT", "HOOK_INVALID", "FEATURE_NOT_FOR_PROVIDER", "ENVIRONMENT_WIDENED")

    def __init__(self, *, judges: bool = False) -> None:
        self.roles = BUILT_ROLES | {"judge"} if judges else BUILT_ROLES

    def run(self, graph: ResolvedGraph, world: CompileWorld) -> Sequence[DraftFinding]:
        findings = []
        for stage in graph.stages.values():
            own = stage.decl.kind_fields
            if not stage.opens_session and "hooks" in own:
                findings.append(
                    _finding(
                        "HOOK_INVALID",
                        "no_session",
                        join(stage.where, "hooks"),
                        "Hooks require a stage that opens a session.",
                    )
                )
            if stage.decl.kind != "agent":
                continue
            role = own.get("role", DEFAULT_ROLE)
            if isinstance(role, str) and role not in self.roles:
                findings.append(
                    _finding(
                        "ROLE_NOT_BUILT",
                        str(role),
                        join(stage.where, "role"),
                        f"Stage `{stage.decl.key}` has the role `{role}`, which is not built yet.",
                    )
                )
            ref = own.get("harness_profile")
            profile = world_item(world, Ref(ref)) if isinstance(ref, str) else None
            if profile and profile.body.get("features") and stage.provider:
                settings = profile.body.get("settings")
                provider = settings.get("provider") if isinstance(settings, Mapping) else None
                if (
                    isinstance(provider, str)
                    and provider.partition("@")[0] != stage.provider.partition("@")[0]
                ):
                    findings.append(
                        _finding(
                            "FEATURE_NOT_FOR_PROVIDER",
                            None,
                            join(stage.where, "harness_profile"),
                            f"Stage `{stage.decl.key}` runs on `{stage.provider}`, and its "
                            "harness profile's features are another provider's.",
                        )
                    )
            findings.extend(_same_model(stage, world))
        return findings


def _same_model(stage: ResolvedStage, world: CompileWorld) -> list[DraftFinding]:
    """GH-200: under a declared `subagents.same_model`, a roster profile names no model other than
    its stage's. Without the policy a profile's own model is allowed and judged by its key."""
    policy = stage.environment.values.get(SAME_MODEL)
    model = stage.environment.values.get("model")
    if policy is None or policy.value is not True or model is None:
        return []
    stage_model = world_item(world, Ref(str(model.value)))
    findings = []
    roster = _effective(stage, "roster")
    for entry in roster:
        use = entry.get("use") if isinstance(entry, Mapping) else None
        profile = world_item(world, Ref(use)) if isinstance(use, str) else None
        settings = profile.body.get("settings") if profile is not None else None
        ref = settings.get("model") if isinstance(settings, Mapping) else None
        own = world_item(world, Ref(ref)) if isinstance(ref, str) else None
        if own is None or (stage_model is not None and own.ref == stage_model.ref):
            continue
        where, phrase = roster_source(stage)
        findings.append(
            DraftFinding(
                "ENVIRONMENT_WIDENED",
                SAME_MODEL,
                where,
                f"The subagent profile `{use}` in {phrase} runs on `{ref}`, and stage "
                f"`{stage.decl.key}` holds its subagents to its own model `{model.value}` "
                "(`subagents.same_model`).",
                "A declared policy holds every subagent to its stage's model.",
                Remedy("Name a profile on the stage's model, or remove the policy where set."),
            )
        )
    return findings
