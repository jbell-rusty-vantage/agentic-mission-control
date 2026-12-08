"""The declared roster and the inherited lifetime and depth ceilings (chapter 09)."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from mission_control.domain.engine.compiler.compile_types import FragmentReference
from mission_control.domain.engine.compiler.layer_rules import CeilingSetting, SingleSetting
from mission_control.domain.engine.compiler.registry.registered_check import (
    SettingRule,
    StaticFragment,
)

PROFILE_REF = "^agent_profile:[a-z0-9][a-z0-9_-]*@([0-9][0-9a-z.]*|latest)$"
NAME_PATTERN = "^[a-z0-9][a-z0-9_-]{0,47}$"


def roster_name(entry: Mapping[str, object]) -> str:
    return str(entry.get("name") or str(entry["use"]).split(":")[1].split("@")[0])


@dataclass(frozen=True)
class RosterSetting(SingleSetting):
    name: str = "roster"
    pointer: str = "subagents/roster"
    rule: SettingRule = "list"

    def merge(
        self, items: Sequence[object], dropped: Sequence[str], nearer: object
    ) -> tuple[Sequence[object], Sequence[str]]:
        active = {roster_name(row): row for row in items if isinstance(row, Mapping)}
        drops = list(dropped)
        for row in nearer if isinstance(nearer, (list, tuple)) else ():
            if not isinstance(row, Mapping):
                continue
            if "drop" in row:
                name = str(row["drop"])
                active.pop(name, None)
                drops.append(name)
            else:
                active[roster_name(row)] = row
        return list(active.values()), drops


NAME = {"type": "string", "pattern": NAME_PATTERN}
ROSTER = StaticFragment(
    "09-subagents",
    "environment",
    {
        "type": "object",
        "properties": {
            "subagents": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "max_alive": {"type": "integer", "minimum": 1},
                    "max_depth": {"type": "integer", "minimum": 1, "maximum": 4},
                    "roster": {
                        "type": "array",
                        "maxItems": 32,
                        "items": {
                            "oneOf": [
                                {
                                    "type": "object",
                                    "required": ["drop"],
                                    "additionalProperties": False,
                                    "properties": {"drop": NAME},
                                },
                                {
                                    "type": "object",
                                    "required": ["use"],
                                    "additionalProperties": False,
                                    "properties": {
                                        "use": {
                                            "type": "string",
                                            "pattern": PROFILE_REF,
                                        },
                                        "name": NAME,
                                        "description": {
                                            "type": "string",
                                            "maxLength": 500,
                                            "pattern": "^[^\\r\\n]*$",
                                        },
                                        "workspace": {"enum": ["shared", "copy", "clean"]},
                                    },
                                },
                            ]
                        },
                    },
                },
            }
        },
    },
    (FragmentReference("subagents/roster/*/use", "catalog_item"),),
    settings=(
        RosterSetting(),
        CeilingSetting("max_alive", "subagents/max_alive"),
        CeilingSetting("max_depth", "subagents/max_depth"),
    ),
)
