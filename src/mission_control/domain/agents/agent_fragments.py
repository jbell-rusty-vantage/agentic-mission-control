"""Profile ownership and limits shared by catalog validation and compilation."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal, get_args

from mission_control.domain.agents.lifecycle_events import LIFECYCLE_EVENTS, MAX_MATCH
from mission_control.domain.engine.compiler.accepted_names import find_item
from mission_control.domain.engine.compiler.compile_types import (
    CatalogItem,
    CompileWorld,
    FragmentReference,
    Layer,
)
from mission_control.domain.engine.compiler.layer_rules import SingleSetting
from mission_control.domain.engine.compiler.manifest_types import Ref, StageDecl
from mission_control.domain.engine.compiler.registry.registered_check import (
    SettingRule,
    StaticFragment,
)
from mission_control.domain.engine.compiler.transfer_contracts import HANDOFF
from mission_control.domain.engine.expressions import FactType

Role = Literal["worker", "judge", "condense"]
BUILT_ROLES: frozenset[Role] = frozenset({"worker", "condense"})
DEFAULT_ROLE: Role = "worker"

OWNER = "08-agent-configuration"
MAX_INSTRUCTION = 32_768
MAX_CAPABILITIES = 64
MAX_HOOKS = 32
MAX_FOLLOWS = 32
DEFAULT_MIN_AGE_HOURS = 24
MAX_MIN_AGE_HOURS = 8_760


@dataclass(frozen=True)
class ProfileKey:
    pointer: str
    layer: Layer

    def values(self, item: CatalogItem) -> Mapping[str, object]:
        settings = item.body.get("settings")
        return settings if isinstance(settings, Mapping) else {}


@dataclass(frozen=True)
class CapabilitiesSetting(SingleSetting):
    name: str = "capabilities"
    pointer: str = "capabilities"
    rule: SettingRule = "authority"

    def narrows(self, nearer: object, inherited: object) -> bool:
        return (
            isinstance(nearer, (list, tuple))
            and isinstance(inherited, (list, tuple))
            and all(isinstance(ref, str) for ref in inherited)
            and all(isinstance(ref, str) and ref in inherited for ref in nearer)
        )


@dataclass(frozen=True)
class HooksSetting(SingleSetting):
    name: str = "hooks"
    pointer: str = "hooks"
    rule: SettingRule = "list"

    def merge(
        self, items: Sequence[object], dropped: Sequence[str], nearer: object
    ) -> tuple[Sequence[object], Sequence[str]]:
        active, drops = list(items), list(dropped)
        for entry in nearer if isinstance(nearer, (tuple, list)) else ():
            if isinstance(entry, Mapping) and isinstance(drop := entry.get("drop"), str):
                active = [
                    row
                    for row in active
                    if not (
                        isinstance(row, Mapping) and str(row.get("use")).partition("@")[0] == drop
                    )
                ]
                if drop not in drops:
                    drops.append(drop)
            else:
                active.append(entry)
        return active, drops


class AgentKind(StaticFragment):
    def facts_given(self, stage: StageDecl, world: CompileWorld | None) -> Mapping[str, FactType]:
        return {"accepted": "boolean"} if stage.kind_fields.get("role") == "judge" else {}


def _ref(kind: str) -> dict[str, object]:
    return {"type": "string", "pattern": rf"^{kind}:[a-z0-9][a-z0-9_-]*@([0-9][0-9a-z.]*|latest)$"}


def _object(properties: dict[str, object], *required: str) -> dict[str, object]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(required),
        "additionalProperties": False,
    }


def _refs(*pointers: str) -> tuple[FragmentReference, ...]:
    return tuple(FragmentReference(p, "catalog_item") for p in pointers)


AGENT_KIND_FRAGMENT = AgentKind(
    OWNER,
    "kind:agent",
    {
        "type": "object",
        "properties": {
            "instruction": {"type": "string", "maxLength": MAX_INSTRUCTION},
            "role": {"enum": list(get_args(Role))},
            "handoff_for": HANDOFF,
            "workspace": {
                "oneOf": [
                    {"const": "fresh"},
                    {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["continue"],
                        "properties": {
                            "continue": {"type": "string", "pattern": "^[a-zA-Z_][a-zA-Z0-9_-]*$"}
                        },
                    },
                ]
            },
            "agent_profile": _ref("agent_profile"),
            "harness_profile": _ref("harness_profile"),
        },
    },
    _refs("agent_profile", "harness_profile"),
    layers=(
        ProfileKey("agent_profile", "agent_profile"),
        ProfileKey("harness_profile", "harness_profile"),
    ),
    needs_output=True,
    opens_session=True,
    allows_sources=frozenset({"navigation", "records"}),
)

WORKFLOW_FRAGMENT = StaticFragment(
    OWNER,
    "workflow",
    _object(
        {
            "workflow_profile": _ref("workflow_profile"),
            "follows": {
                "type": "array",
                "maxItems": MAX_FOLLOWS,
                "items": _object(
                    {
                        "item": _ref("[a-z][a-z0-9_]*"),
                        "min_age_hours": {
                            "type": "integer",
                            "minimum": 0,
                            "maximum": MAX_MIN_AGE_HOURS,
                        },
                    },
                    "item",
                ),
            },
        }
    ),
    _refs("workflow_profile", "follows/*/item"),
    layers=(ProfileKey("workflow_profile", "workflow_profile"),),
)

ENVIRONMENT_FRAGMENT = StaticFragment(
    OWNER,
    "environment",
    _object(
        {
            "capabilities": {
                "type": "array",
                "maxItems": MAX_CAPABILITIES,
                "uniqueItems": True,
                "items": _ref("(skill|mcp_server|plugin)"),
            }
        }
    ),
    _refs("capabilities/*"),
    settings=(CapabilitiesSetting(),),
)

STAGE_FRAGMENT = StaticFragment(
    OWNER,
    "stage",
    _object(
        {
            "hooks": {
                "type": "array",
                "maxItems": MAX_HOOKS,
                "items": {
                    "type": "object",
                    "if": {"required": ["drop"]},
                    "then": _object(
                        {"drop": {"type": "string", "pattern": "^hook:[a-z0-9][a-z0-9_-]*$"}},
                        "drop",
                    ),
                    "else": _object(
                        {
                            "use": _ref("hook"),
                            "on": {"enum": list(LIFECYCLE_EVENTS)},
                            "match": {"type": "string", "minLength": 1, "maxLength": MAX_MATCH},
                            "emit": {"type": "string"},
                            "required": {"type": "boolean"},
                        },
                        "use",
                        "on",
                    ),
                },
            }
        }
    ),
    _refs("hooks/*/use"),
    settings=(HooksSetting(),),
)


def fragments(*, judges: bool = False) -> tuple[StaticFragment, ...]:
    agent = AGENT_KIND_FRAGMENT
    if judges:
        properties = agent.document["properties"]
        assert isinstance(properties, dict)
        agent = replace(
            agent,
            document={**agent.document, "properties": {**properties, "rubric": _ref("rubric")}},
            references=(*agent.references, *_refs("rubric")),
        )
    return agent, WORKFLOW_FRAGMENT, ENVIRONMENT_FRAGMENT, STAGE_FRAGMENT


def world_item(world: CompileWorld, written: Ref) -> CatalogItem | None:
    return find_item(world, written)
