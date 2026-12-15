"""The sandbox of a stage, as sealed (10, 7.4), with FV-D263's installation default.

Pure. FV-D263 (2026-12-08) replaces "a stage with no recipe runs as before": every agent stage
works in a sandbox, and a stage whose layers give no recipe gets the installation's default
recipe, locked, size `small`. `stage_sandbox` therefore never answers None for an agent stage; a
configuration sealed before this version holds no `sandbox` and keeps the state backend.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import cast

from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.sandbox.research_workspace import WorkspaceLayout, layout_setting
from mission_control.domain.sandbox.sandbox_provider_table import named_recipes
from mission_control.domain.sandbox.sandbox_rules import (
    NetworkRule,
    Recipe,
    SecretGrant,
    SizeName,
    model_route,
    recipe_hash,
)
from mission_control.domain.sandbox.schema_workspace import (
    SchemaWorkspace,
    schema_lines,
    schema_setting,
)

# The installation's default sandbox provider, for a stage whose layers name none (FV-D263, kept
# by the owner's ruling OR-1 of 2026-12-09: Docker stays the default). Daytona is opt-in, by a
# stage's `environment.sandbox.provider` or the installation setting `MC_SANDBOX_PROVIDER`.
DEFAULT_PROVIDER = "docker"
PROVIDERS_BUILT = ("daytona", "docker", "langsmith")
_installation = {"provider": DEFAULT_PROVIDER}


def installation_provider() -> str:
    """The sandbox provider this installation gives a stage that names none."""
    return _installation["provider"]


def use_installation_provider(key: str | None) -> str:
    """Set once by a process at its start from `MC_SANDBOX_PROVIDER` (the API's compile and seal,
    and the work process's planned stages, read the same value)."""
    chosen = key or DEFAULT_PROVIDER
    if chosen not in PROVIDERS_BUILT:
        raise ValueError(f"MC_SANDBOX_PROVIDER: no sandbox provider `{chosen}` is built")
    _installation["provider"] = chosen
    return chosen


DEFAULT_RECIPE = "default"  # the installation's named recipe a stage with none gets (FV-D263)
SETTINGS = (
    "sandbox_provider",
    "network",
    "recipe",
    "sandbox_size",
    "sandbox_env",
    "grants",
    "schema_workspace",
    "workspace_layout",
    "required_tools",
)
PLAN_COMMAND_CHARS = 200


@dataclass(frozen=True)
class SandboxConfig:
    provider: str
    network: NetworkRule
    image: str
    setup: tuple[str, ...]
    recipe_hash: Hash
    size: SizeName
    hosts: tuple[str, ...] = ()
    secrets: tuple[SecretGrant, ...] = ()
    env: Mapping[str, str] = field(default_factory=dict)
    default_recipe: bool = field(
        default=False, metadata={"canonical_default": True, "omit_default": True}
    )
    # The stage's schema workspace (schema_workspace.py); the seal writes its bundle's digest.
    schema_workspace: SchemaWorkspace | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    workspace_layout: WorkspaceLayout | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    required_tools: tuple[str, ...] = field(
        default=(), metadata={"canonical_default": True, "omit_default": True}
    )

    @property
    def recipe(self) -> Recipe:
        return Recipe(self.image, self.setup)


def _value(values: Mapping[str, object], name: str) -> object | None:
    found = values.get(name)
    return getattr(found, "value", found) if found is not None else None


def stage_recipe(raw: object) -> Recipe | None:
    """A recipe written inline, or the installation recipe a name gives; None for a name the
    installation has not (compile refuses it: `SANDBOX_INVALID`, `unknown_recipe`)."""
    if isinstance(raw, Mapping):
        setup = raw.get("setup", ())
        return Recipe(
            str(raw["image"]),
            tuple(str(c) for c in cast(Sequence[object], setup)) if setup else (),
        )
    return named_recipes().get(str(raw if raw is not None else DEFAULT_RECIPE))


def stage_sandbox(
    values: Mapping[str, object], default_provider: str | None = None
) -> SandboxConfig:
    """`values` are a stage's effective environment values (03's `EffectiveValue` by name)."""
    raw = _value(values, "recipe")
    recipe = stage_recipe(raw)
    if recipe is None:
        raise ValueError(f"no recipe is named {raw!r}")
    default = raw is None
    grants = _value(values, "grants")
    grants = grants if isinstance(grants, Mapping) else {}
    hosts = sorted({str(h).lower() for h in cast(Sequence[object], grants.get("hosts", ()))})
    secrets = []
    seen: set[str] = set()
    for entry in cast(Sequence[Mapping[str, object]], grants.get("secrets", ())):
        name = str(entry["secret"]).removeprefix("secret:")
        if name in seen:
            continue
        seen.add(name)
        secrets.append(
            SecretGrant(
                name,
                tuple(str(h) for h in cast(Sequence[object], entry.get("hosts", ()))),
                str(entry.get("header", "Authorization")),
                str(entry.get("format", "Bearer {value}")),
            )
        )
    env = _value(values, "sandbox_env")
    return SandboxConfig(
        str(_value(values, "sandbox_provider") or default_provider or installation_provider()),
        cast(NetworkRule, _value(values, "network") or "locked"),
        recipe.image,
        recipe.setup,
        recipe_hash(recipe),
        cast(SizeName, _value(values, "sandbox_size") or "small"),
        tuple(hosts),
        tuple(sorted(secrets, key=lambda g: g.name)),
        {str(k): str(v) for k, v in sorted(env.items())} if isinstance(env, Mapping) else {},
        default,
        schema_setting(_value(values, "schema_workspace")),
        layout_setting(_value(values, "workspace_layout")),
        tuple(cast(Sequence[str], _value(values, "required_tools") or ())),
    )


def sandbox_lines(sandbox: SandboxConfig | None, address: str) -> tuple[str, ...]:
    if sandbox is None:
        return ()
    origin = " (the installation's default recipe)" if sandbox.default_recipe else ""
    lines = [
        f"Stage `{address}` works in a {sandbox.network} sandbox of `{sandbox.provider}`, size "
        f"`{sandbox.size}`, built from `{sandbox.image}`{origin}."
    ]
    for command in sandbox.setup:
        if len(command) > PLAN_COMMAND_CHARS:
            more = len(command) - PLAN_COMMAND_CHARS
            lines.append(
                f"Its recipe runs: `{command[:PLAN_COMMAND_CHARS]}` ({more} characters more)."
            )
        else:
            lines.append(f"Its recipe runs: `{command}`.")
    if sandbox.network == "networked":
        lines.append("It may reach: " + ", ".join(sandbox.hosts) + ".")
    for grant in sandbox.secrets:
        lines.append(
            f"The key `{grant.name}` is added, outside the sandbox, to requests for "
            + ", ".join(grant.hosts)
            + "."
        )
    lines.extend(schema_lines(sandbox.schema_workspace, address))
    if sandbox.required_tools:
        lines.append(
            "Required executables before the first turn: " + ", ".join(sandbox.required_tools) + "."
        )
    if layout := sandbox.workspace_layout:
        lines.append(
            f"Stage `{address}` uses /workspace/START_HERE.md ({layout.digest}). "
            f"Folders: {', '.join(layout.directories)}. "
            f"Save Firecrawl results: {layout.save_firecrawl}. "
            f"Expose workspace artifacts to authorized record readers: {layout.capture}."
        )
    return tuple(lines)


def hosts_of(cfg: object) -> tuple[str, ...]:
    """Every host the configuration reaches (10, 7.4): the sandbox's granted hosts, the URL
    host of each MCP server, and the host of each roster subagent's own model where it is not
    the stage model's (GH-200), sorted, each once."""
    from urllib.parse import urlsplit

    found: set[str] = set()
    sandbox = getattr(cfg, "sandbox", None)
    if sandbox is not None:
        found.update(sandbox.hosts)
    for server in getattr(cfg, "mcp_servers", ()):
        host = urlsplit(server.url).hostname
        if host:
            found.add(host.lower())
    stage_model = getattr(cfg, "model", None)
    stage_host = model_route(stage_model.body)[1] if stage_model is not None else None
    for child in getattr(cfg, "roster", ()):
        host = model_route(child.model.body)[1] if child.model is not None else None
        if host and host != stage_host:
            found.add(host.lower())
    return tuple(sorted(found))
