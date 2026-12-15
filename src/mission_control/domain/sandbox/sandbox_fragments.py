"""The key `environment.sandbox`, its seven settings, and the profile rows (10, 7.2).

Pure. `release_registries()` registers `SANDBOX_FRAGMENT`; its settings are combined by 03's layer
pass. FV-D263: a stage with no recipe gets the installation's default one (sandbox_configuration).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from mission_control.domain.engine.compiler.layer_rules import SingleSetting
from mission_control.domain.engine.compiler.registry.registered_check import (
    SettingRule,
    StaticFragment,
)
from mission_control.domain.sandbox.research_workspace import LAYOUT_SCHEMA
from mission_control.domain.sandbox.sandbox_rules import (
    ENV_NAME,
    HEADER_NAME,
    HOST_PATTERN,
    IMAGE_PATTERN,
    MAX_ENV,
    MAX_HOSTS,
    MAX_SECRET_GRANTS,
    MAX_SETUP,
    MAX_SETUP_CHARS,
    OWNER,
    SECRET_NAME,
    SIZE_ORDER,
    grants_narrow,
)
from mission_control.domain.sandbox.schema_workspace import MODES, SCOPE_PATTERN

HOST = {"type": "string", "pattern": HOST_PATTERN}
RECIPE = {
    "type": "object",
    "additionalProperties": False,
    "required": ["image"],
    "properties": {
        "image": {"type": "string", "pattern": IMAGE_PATTERN},
        "setup": {
            "type": "array",
            "maxItems": MAX_SETUP,
            "items": {"type": "string", "minLength": 1, "maxLength": MAX_SETUP_CHARS},
        },
    },
}
GRANT = {
    "type": "object",
    "additionalProperties": False,
    "required": ["secret", "hosts"],
    "properties": {
        "secret": {"type": "string", "pattern": "^secret:" + SECRET_NAME.removeprefix("^")},
        "hosts": {"type": "array", "minItems": 1, "maxItems": 8, "items": HOST},
        "header": {
            "type": "string",
            "pattern": HEADER_NAME,
            "not": {
                "pattern": "(?i)^(host|content-length|transfer-encoding|connection|"
                "proxy-authorization)$"
            },
        },
        "format": {"type": "string", "maxLength": 200, "pattern": r"^[^\n\r]*\{value\}[^\n\r]*$"},
    },
}
GRANTS = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "hosts": {"type": "array", "maxItems": MAX_HOSTS, "items": HOST},
        "secrets": {"type": "array", "maxItems": MAX_SECRET_GRANTS, "items": GRANT},
    },
}
ENV = {
    "type": "object",
    "maxProperties": MAX_ENV,
    "propertyNames": {"pattern": ENV_NAME},
    "additionalProperties": {"type": "string", "maxLength": 1000},
}
SCHEMA_WORKSPACE = {
    "type": "object",
    "additionalProperties": False,
    "required": ["scope"],
    "properties": {
        "scope": {"type": "string", "pattern": SCOPE_PATTERN},
        "mode": {"enum": list(MODES)},
    },
}
REQUIRED_TOOLS = {
    "type": "array",
    "maxItems": 32,
    "uniqueItems": True,
    "items": {"type": "string", "pattern": "^[a-zA-Z0-9_][a-zA-Z0-9_.+-]{0,79}$"},
}
SANDBOX = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "provider": {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,31}$"},
        "network": {"enum": ["locked", "networked"]},
        "recipe": {"oneOf": [RECIPE, {"type": "string", "pattern": "^[a-z][a-z0-9_-]{0,31}$"}]},
        "size": {"enum": list(SIZE_ORDER)},
        "env": ENV,
        "grants": GRANTS,
        "schema_workspace": SCHEMA_WORKSPACE,
        "workspace_layout": LAYOUT_SCHEMA,
        "required_tools": REQUIRED_TOOLS,
    },
}
# The settings' values as a profile gives them (08's table of profile settings; 10, 7.2).
PROFILE_SETTINGS: Mapping[str, tuple[Mapping[str, object], frozenset[str]]] = {
    "sandbox_provider": (
        SANDBOX["properties"]["provider"],  # type: ignore[index]
        frozenset({"harness_profile", "workflow_profile"}),
    ),
    "network": (
        SANDBOX["properties"]["network"],  # type: ignore[index]
        frozenset({"harness_profile", "workflow_profile"}),
    ),
    "recipe": (SANDBOX["properties"]["recipe"], frozenset({"harness_profile"})),  # type: ignore[index]
    "sandbox_size": (
        SANDBOX["properties"]["size"],  # type: ignore[index]
        frozenset({"harness_profile", "workflow_profile"}),
    ),
    "sandbox_env": (ENV, frozenset({"harness_profile"})),
    "grants": (GRANTS, frozenset({"harness_profile", "workflow_profile"})),
    "schema_workspace": (SCHEMA_WORKSPACE, frozenset({"harness_profile", "workflow_profile"})),
    "workspace_layout": (LAYOUT_SCHEMA, frozenset({"harness_profile", "workflow_profile"})),
    "required_tools": (REQUIRED_TOOLS, frozenset({"harness_profile", "workflow_profile"})),
}


@dataclass(frozen=True)
class NetworkSetting(SingleSetting):
    rule: SettingRule = "authority"

    def narrows(self, nearer: object, inherited: object) -> bool:
        return nearer == inherited or nearer == "locked"


@dataclass(frozen=True)
class GrantsSetting(SingleSetting):
    rule: SettingRule = "authority"

    def narrows(self, nearer: object, inherited: object) -> bool:
        return (
            isinstance(nearer, Mapping)
            and isinstance(inherited, Mapping)
            and grants_narrow(nearer, inherited)
        )


SANDBOX_FRAGMENT = StaticFragment(
    OWNER,
    "environment",
    {"type": "object", "properties": {"sandbox": SANDBOX}},
    (),
    settings=(
        SingleSetting("sandbox_provider", "sandbox/provider"),
        NetworkSetting("network", "sandbox/network"),
        SingleSetting("recipe", "sandbox/recipe"),
        SingleSetting("sandbox_size", "sandbox/size"),
        SingleSetting("sandbox_env", "sandbox/env"),
        GrantsSetting("grants", "sandbox/grants"),
        SingleSetting("schema_workspace", "sandbox/schema_workspace"),
        SingleSetting("workspace_layout", "sandbox/workspace_layout"),
        SingleSetting("required_tools", "sandbox/required_tools"),
    ),
)
