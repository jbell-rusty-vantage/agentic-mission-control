"""The check `sandbox_rules` and 10's codes (10, 7.3).

Pure. For each stage that opens a session it judges the stage's effective sandbox: a recipe the
installation names, a sandbox provider of the table, each ability the stage needs at a qualified
cell, and the rules of a locked sandbox. The clauses on secrets, the ceiling and Mission
Control's own hosts read MCB-28's store and are MCB-28's and MCB-30's.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import ClassVar, Literal
from urllib.parse import urlsplit

from mission_control.domain.agents.agent_fragments import world_item
from mission_control.domain.agents.subagent_fragments import roster_source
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
from mission_control.domain.sandbox.sandbox_configuration import installation_provider, stage_recipe
from mission_control.domain.sandbox.sandbox_provider_table import judge_ability, sandbox_providers
from mission_control.domain.sandbox.sandbox_rules import (
    EVERY_HOST,
    OWNER,
    RESERVED_ENV,
    VENDOR_HOSTS,
    host_matches,
    hosts_narrow,
    model_route,
    size_within,
)
from mission_control.domain.sandbox.schema_workspace import installation_schema_scopes

_SANDBOX_ONLY: tuple[CodeEntry, ...] = (
    CodeEntry(
        "SANDBOX_INVALID",
        "refusal",
        OWNER,
        (
            "no_recipe",
            "unknown_recipe",
            "locked_with_grants",
            "secret_twice",
            "reserved_env",
            "unknown_schema_scope",
        ),
        "fixable",
        False,
        "A sandbox is built from a recipe the installation knows, a locked sandbox reaches "
        "nothing, and a schema workspace names a scope the installation has.",
        "Give a recipe, name one of the installation's schema scopes, or remove the key named.",
    ),
    CodeEntry(
        "SANDBOX_PROVIDER_UNKNOWN",
        "refusal",
        OWNER,
        (),
        "fixable",
        False,
        "A sandbox provider is one of the adapters built.",
        "Use one of the installation's sandbox providers.",
    ),
    CodeEntry(
        "SANDBOX_PROVIDER_ABSENT",
        "refusal",
        OWNER,
        (),
        "needs_person",
        False,
        "A hosted sandbox provider is called only with a key the owner has stored.",
        "The owner stores its key with `access_secret_put`.",
    ),
    CodeEntry(
        "SANDBOX_ABILITY_ABSENT",
        "refusal",
        OWNER,
        (
            "build_from_recipe",
            "snapshot_restore",
            "stop_resume",
            "named_sizes",
            "network_allow_list",
            "keys_outside",
            "files_in_out",
            "locked_network",
            "size",
        ),
        "fixable",
        False,
        "A sandbox provider is used only at the level it has declared (SD-49).",
        "Choose another sandbox provider, or ask for less.",
    ),
    CodeEntry(
        "SANDBOX_ABILITY_NOT_QUALIFIED",
        "refusal",
        OWNER,
        (
            "build_from_recipe",
            "snapshot_restore",
            "stop_resume",
            "named_sizes",
            "network_allow_list",
            "keys_outside",
            "files_in_out",
            "locked_network",
        ),
        "fixable",
        False,
        "A guarantee is used only where a test against the real sandbox provider has proven it.",
        "Choose another sandbox provider.",
    ),
    CodeEntry(
        "SANDBOX_UNAVAILABLE",
        "refusal",
        OWNER,
        ("recipe", "lost", "quota"),
        "needs_person",
        False,
        "A recipe's command failed, the sandbox is gone, or the sandbox provider refused.",
        "Fix the recipe, or run the stage again.",
    ),
    CodeEntry(
        "SNAPSHOT_TOO_LARGE",
        "refusal",
        OWNER,
        (),
        "needs_person",
        False,
        "A workspace snapshot is one object of at most 1 GiB at this version.",
        "Remove files from the workspace.",
    ),
)


def _code(code: str, reasons: Sequence[str], kind: Literal["fixable", "needs_person"], meaning: str,
          remedy: str, retry: bool = False) -> CodeEntry:  # fmt: skip
    return CodeEntry(code, "refusal", OWNER, tuple(reasons), kind, retry, meaning, remedy)


# The Secrets module's codes and the clause on keys (7.3, 7.5), MCB-28.
SECRET_CODES = (
    _code(
        "HOST_NOT_GRANTABLE",
        ("ceiling", "mission_control"),
        "needs_person",
        "A host reaches a run only inside the ceiling the owner set, and never Mission "
        "Control's own (SD-143; SD-169).",
        "The owner widens the ceiling, or the grant is removed.",
    ),
    _code(
        "SECRET_NOT_GRANTABLE",
        ("unknown", "archived", "no_key", "host_outside_secret", "host_not_granted"),
        "needs_person",
        "A secret reaches a run only by name, to hosts its owner listed (SD-143).",
        "The owner stores the secret or widens its hosts, or the grant is removed.",
    ),
    _code(
        "SECRET_UNAVAILABLE",
        ("archived", "unknown", "cipher"),
        "needs_person",
        "A secret that is archived or gone stops working at its next use (SD-145).",
        "The owner stores the secret again.",
    ),
    _code(
        "SECRET_INVALID",
        ("name", "value", "hosts", "limit", "too_many"),
        "fixable",
        "A secret has a name, a value and the hosts it may be sent to.",
        "Correct the field named.",
    ),
    _code(
        "SECRET_NOT_FOUND",
        (),
        "fixable",
        "A secret is archived by the name it was stored under.",
        "Use access_secret_list.",
    ),
    _code(
        "HOST_CEILING_INVALID",
        ("pattern", "too_many"),
        "fixable",
        "A ceiling is `*`, or at most 256 host names, each with at most one leading `*.`.",
        "Correct the pattern named.",
    ),
)
SANDBOX_CODES = (*_SANDBOX_ONLY, *SECRET_CODES)
_ENTRIES = {entry.code: entry for entry in SANDBOX_CODES}
LOOKUP_KEYS = ("secrets", "ceiling", "own_hosts")


def _value(stage: ResolvedStage, name: str) -> object | None:
    found = stage.environment.values.get(name)
    return found.value if found is not None else None


def _finding(code: str, reason: str | None, stage: ResolvedStage, what: str) -> DraftFinding:
    entry = _ENTRIES[code]
    where = (
        join(stage.where, "environment", "sandbox")
        if stage.expanded_from is None
        else (stage.where)
    )
    return DraftFinding(code, reason, where, what, entry.meaning, Remedy(entry.what_to_change))


def _key_finding(code: str, reason: str | None, where: str, what: str) -> DraftFinding:
    entry = _ENTRIES[code]
    return DraftFinding(code, reason, where, what, entry.meaning, Remedy(entry.what_to_change))  # type: ignore[arg-type]


def _host_of(url: object) -> str | None:
    if not isinstance(url, str):
        return None
    return urlsplit(url).hostname


def _setting(stage: ResolvedStage, field: str) -> object:
    setting = stage.environment.values.get(field)
    return setting.value if setting is not None else None


def _has_grants(value: object) -> bool:
    if isinstance(value, Mapping):
        return "grants" in value or any(_has_grants(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(_has_grants(v) for v in value)
    return False


def _grant_findings(
    stage: ResolvedStage,
    secrets: Mapping[object, object],
    ceiling: Sequence[str],
    own: Sequence[str],
) -> list[DraftFinding]:
    """7.3's clauses on a stage's granted hosts and secrets (R-10-28, R-10-39, R-10-76)."""
    grants = _value(stage, "grants")
    if not isinstance(grants, Mapping):
        return []
    out: list[DraftFinding] = []
    address = stage.address
    raw_hosts = grants.get("hosts")
    hosts = [str(h) for h in raw_hosts] if isinstance(raw_hosts, (list, tuple)) else []
    for host in hosts:
        bare = host.removeprefix("*.")
        if any(host_matches(p, bare) or host_matches(host, p.removeprefix("*.")) for p in own):
            out.append(_finding("HOST_NOT_GRANTABLE", "mission_control", stage,
                                f"`{host}` cannot be granted: `mission_control`."))  # fmt: skip
    outside = [h for h in hosts if not hosts_narrow([h], ceiling)]
    if outside:
        out.append(_finding("HOST_NOT_GRANTABLE", "ceiling", stage,
                            f"`{', '.join(outside)}` cannot be granted: `ceiling`."))  # fmt: skip
    raw_secrets = grants.get("secrets")
    for grant in raw_secrets if isinstance(raw_secrets, (list, tuple)) else ():
        if not isinstance(grant, Mapping):
            continue
        name = str(grant.get("secret", "")).removeprefix("secret:")
        raw = grant.get("hosts")
        granted = [str(h) for h in raw] if isinstance(raw, (list, tuple)) else []
        row = secrets.get(name)
        reason = None
        if not isinstance(row, Mapping):
            reason = "unknown"
        elif row.get("state") != "active":
            reason = "archived"
        else:
            own_hosts = row.get("hosts")
            listed = [str(h) for h in own_hosts] if isinstance(own_hosts, list) else []
            if not hosts_narrow(granted, listed):
                reason = "host_outside_secret"
            elif not hosts_narrow(granted, hosts):
                reason = "host_not_granted"
        if reason:
            what = f"`secret:{name}` cannot be granted to `{address}`: `{reason}`."
            out.append(_finding("SECRET_NOT_GRANTABLE", reason, stage, what))
    return out


class SandboxRules:
    name = "sandbox_rules"
    owner = OWNER
    phase: ClassVar[Literal["compile"]] = "compile"
    codes = (
        "SANDBOX_INVALID",
        "SANDBOX_PROVIDER_UNKNOWN",
        "SANDBOX_PROVIDER_ABSENT",
        "SANDBOX_ABILITY_ABSENT",
        "SANDBOX_ABILITY_NOT_QUALIFIED",
        "HOST_NOT_GRANTABLE",
        "SECRET_NOT_GRANTABLE",
    )

    def __init__(self, default_provider: str | None = None) -> None:
        self.fixed_provider = default_provider

    @property
    def default_provider(self) -> str:
        return self.fixed_provider or installation_provider()

    def lookup_keys(self, document: Mapping[str, object], world: CompileWorld) -> Sequence[str]:
        # Read only where an item the compile read sends a secret: a vendor or gateway model, or
        # an MCP server (its URL meets the ceiling). A scripted-only draft reads nothing more.
        catalog = world.catalog.items.values() if world.catalog is not None else ()
        if _has_grants(document) or any(_has_grants(i.body) for i in catalog):
            return LOOKUP_KEYS
        # A hosted sandbox provider's key: the installation's default, or one a stage names.
        hosted = [k for k, e in sandbox_providers().items() if e.needs_secret]
        text = str(document)
        if self.default_provider in hosted or any(f"'{k}'" in text for k in hosted):
            return LOOKUP_KEYS
        for item in (*world.items.values(), *catalog):
            kind = str(item.ref).partition(":")[0]
            if kind == "mcp_server" or (
                kind == "model" and item.body.get("kind") in ("vendor", "gateway")
            ):
                return LOOKUP_KEYS
        return ()

    def run(self, graph: ResolvedGraph, world: CompileWorld) -> Sequence[DraftFinding]:
        values = world.lookups.get(self.name, {})
        raw_secrets = values.get("secrets")
        secrets = raw_secrets if isinstance(raw_secrets, Mapping) else {}
        raw_ceiling = values.get("ceiling")
        ceiling = [str(h) for h in raw_ceiling] if isinstance(raw_ceiling, list) else [EVERY_HOST]
        raw_own = values.get("own_hosts")
        own = [str(h) for h in raw_own] if isinstance(raw_own, list) else []
        findings: list[DraftFinding] = []
        for stage in graph.stages.values():
            if stage.opens_session:
                findings.extend(self.judge(stage, secrets if "secrets" in values else None))
                findings.extend(self._keys(stage, world, secrets, ceiling))
                findings.extend(_grant_findings(stage, secrets, ceiling, own))
        return findings

    def judge(
        self, stage: ResolvedStage, store: Mapping[object, object] | None = None
    ) -> list[DraftFinding]:
        out: list[DraftFinding] = []
        address = stage.address
        recipe = _value(stage, "recipe")
        if stage_recipe(recipe) is None:
            out.append(
                _finding(
                    "SANDBOX_INVALID",
                    "unknown_recipe",
                    stage,
                    f"The sandbox of `{address}` is not valid: no recipe is named `{recipe}`.",
                )
            )
        schema = _value(stage, "schema_workspace")
        scope = schema.get("scope") if isinstance(schema, Mapping) else None
        if scope is not None and scope not in installation_schema_scopes():
            have = (
                ", ".join(sorted(installation_schema_scopes()))
                or "none (no MC_SCHEMA_WORKSPACE_DIR)"
            )
            out.append(
                _finding(
                    "SANDBOX_INVALID",
                    "unknown_schema_scope",
                    stage,
                    f"The sandbox of `{address}` is not valid: the installation has no schema "
                    f"scope `{scope}` (it has: {have}).",
                )
            )
        key = str(_value(stage, "sandbox_provider") or self.default_provider)
        if _value(stage, "workspace_layout") is not None and key != "docker":
            out.append(
                _finding(
                    "SANDBOX_ABILITY_ABSENT",
                    "files_in_out",
                    stage,
                    f"Stage `{address}` requires Docker for managed workspace files.",
                )
            )
        entry = sandbox_providers().get(key)
        if entry is None:
            out.append(
                _finding(
                    "SANDBOX_PROVIDER_UNKNOWN",
                    None,
                    stage,
                    f"`{key}` is not a sandbox provider of this installation.",
                )
            )
            return out
        if entry.needs_secret and store is not None:
            row = store.get(entry.needs_secret)
            if not isinstance(row, Mapping) or row.get("state") != "active":
                out.append(
                    _finding(
                        "SANDBOX_PROVIDER_ABSENT",
                        None,
                        stage,
                        f"`{key}` needs the key `secret:{entry.needs_secret}`, which the owner "
                        "has not stored.",
                    )
                )
        network = str(_value(stage, "network") or "locked")
        size = str(_value(stage, "sandbox_size") or "small")
        grants = _value(stage, "grants")
        grants = grants if isinstance(grants, Mapping) else {}
        secrets = [s for s in grants.get("secrets", ()) if isinstance(s, Mapping)]
        needs = ["build_from_recipe", "files_in_out", "named_sizes"]
        needs.append("locked_network" if network == "locked" else "network_allow_list")
        if secrets:
            needs.append("keys_outside")
        for ability in needs:
            verdict = judge_ability(entry.cells.get(ability))
            if verdict == "absent":
                out.append(
                    _finding(
                        "SANDBOX_ABILITY_ABSENT",
                        ability,
                        stage,
                        f"`{key}` cannot give `{address}` what it asks: `{ability}`.",
                    )
                )
            elif verdict == "not_qualified":
                out.append(
                    _finding(
                        "SANDBOX_ABILITY_NOT_QUALIFIED",
                        ability,
                        stage,
                        f"`{key}` has not proven `{ability}`.",
                    )
                )
        if size in ("small", "medium", "large") and not size_within(size, entry.largest):  # type: ignore[arg-type]
            out.append(
                _finding(
                    "SANDBOX_ABILITY_ABSENT",
                    "size",
                    stage,
                    f"`{key}` cannot give `{address}` what it asks: `size`.",
                )
            )
        env = _value(stage, "sandbox_env")
        for name in env if isinstance(env, Mapping) else ():
            if str(name).startswith("MC_") or name in RESERVED_ENV:
                out.append(
                    _finding(
                        "SANDBOX_INVALID",
                        "reserved_env",
                        stage,
                        f"The sandbox of `{address}` is not valid: `reserved_env` (`{name}`).",
                    )
                )
        if network == "locked" and (grants.get("hosts") or secrets):
            out.append(
                _finding(
                    "SANDBOX_INVALID",
                    "locked_with_grants",
                    stage,
                    f"The sandbox of `{address}` is not valid: `locked_with_grants`.",
                )
            )
        names = [str(s.get("secret")) for s in secrets]
        if len(names) != len(set(names)):
            out.append(
                _finding(
                    "SANDBOX_INVALID",
                    "secret_twice",
                    stage,
                    f"The sandbox of `{address}` is not valid: `secret_twice`.",
                )
            )
        return out

    def _keys(
        self,
        stage: ResolvedStage,
        world: CompileWorld,
        secrets: Mapping[object, object],
        ceiling: Sequence[str],
    ) -> list[DraftFinding]:
        found: list[DraftFinding] = []
        sends: list[tuple[str, str, str, str]] = []  # (secret, host, item ref, pointer field)
        model_ref = _setting(stage, "model")
        model = world_item(world, Ref(model_ref)) if isinstance(model_ref, str) else None
        if model is not None:
            body = model.body
            route = body.get("kind")
            if route in ("vendor", "gateway"):
                key = body.get("key")
                host = (
                    VENDOR_HOSTS.get(str(body.get("vendor")))
                    if route == "vendor"
                    else _host_of(body.get("base_url"))
                )
                if not isinstance(key, str):
                    found.append(_key_finding(
                        "SECRET_NOT_GRANTABLE", "no_key", setting_source(stage, "model")[0],
                        f"`{model_ref}` names no key: a vendor or gateway model is called "
                        f"only with a stored secret (stage `{stage.decl.key}`).",
                    ))  # fmt: skip
                elif host:
                    sends.append((key, host, str(model_ref), "model"))
        stage_route = model_route(model.body) if model is not None else (None, None)
        found.extend(self._roster_models(stage, world, stage_route, ceiling, sends))
        capabilities = _setting(stage, "capabilities")
        for ref in capabilities if isinstance(capabilities, (list, tuple)) else ():
            if not str(ref).startswith("mcp_server:"):
                continue
            server = world_item(world, Ref(str(ref)))
            if server is None:
                continue
            host = _host_of(server.body.get("url"))
            if host is None:
                continue
            if not any(host_matches(p, host) for p in ceiling):
                found.append(_key_finding(
                    "HOST_NOT_GRANTABLE", "ceiling",
                    join(stage.where, "environment", "capabilities"),
                    f"`{host}` cannot be granted: `ceiling` (the MCP server `{ref}`).",
                ))  # fmt: skip
            headers = server.body.get("headers")
            for name in headers.values() if isinstance(headers, Mapping) else ():
                sends.append((str(name), host, str(ref), "environment/capabilities"))
        for name, host, ref, field in sends:
            row = secrets.get(name)
            # The line to change is where the model or capability was set, which may be a
            # profile the stage names rather than the stage itself (SD-165).
            if field.startswith("subagents/roster:"):
                where, phrase = roster_source(stage)
                layer = f"the subagent profile `{field.partition(':')[2]}` in {phrase}"
            else:
                where, layer = setting_source(stage, field.rsplit("/", 1)[-1])
            reason = None
            if not isinstance(row, Mapping):
                reason = "unknown"
            elif row.get("state") != "active":
                reason = "archived"
            else:
                hosts = row.get("hosts")
                if not any(
                    host_matches(str(p), host) for p in (hosts if isinstance(hosts, list) else [])
                ):
                    reason = "host_outside_secret"
            if reason:
                finding = _key_finding(
                    "SECRET_NOT_GRANTABLE", reason, where,
                    f"`secret:{name}` cannot be granted to `{stage.decl.key}`: `{reason}` "
                    f"(`{ref}`, set by {layer}, sends it to `{host}`).",
                )  # fmt: skip
                other = (
                    "subagent model"
                    if field.startswith("subagents/roster:")
                    else f"`{field.rsplit('/', 1)[-1]}`"
                )
                fix = {
                    "unknown": f"The owner stores `{name}` for `{host}` (`./dev secrets push`, "
                    f"or `access_secret_put`), or set another {other}.",
                    "archived": f"The owner stores `{name}` again, or set another item.",
                    "host_outside_secret": f"The owner adds `{host}` to the hosts of `{name}`.",
                }[reason]
                found.append(replace(finding, remedy=Remedy(fix)))
        return found

    def _roster_models(
        self,
        stage: ResolvedStage,
        world: CompileWorld,
        stage_route: tuple[str | None, str | None],
        ceiling: Sequence[str],
        sends: list[tuple[str, str, str, str]],
    ) -> list[DraftFinding]:
        """GH-200: a roster profile's own model is judged as the stage's model is. A key or host
        the stage's model does not use is added to the stage's seal, so it must be one the owner
        stored for that host, and the host must be inside the ceiling."""
        found: list[DraftFinding] = []
        roster = _setting(stage, "roster")
        for entry in roster if isinstance(roster, (list, tuple)) else ():
            use = entry.get("use") if isinstance(entry, Mapping) else None
            profile = world_item(world, Ref(use)) if isinstance(use, str) else None
            settings = profile.body.get("settings") if profile is not None else None
            ref = settings.get("model") if isinstance(settings, Mapping) else None
            child = world_item(world, Ref(ref)) if isinstance(ref, str) else None
            if child is None or child.body.get("kind") not in ("vendor", "gateway"):
                continue
            key, host = model_route(child.body)
            what = f"`{ref}` (the subagent profile `{use}`)"
            if key is None:
                found.append(_key_finding(
                    "SECRET_NOT_GRANTABLE", "no_key", roster_source(stage)[0],
                    f"{what} names no key: a vendor or gateway model is called only with a "
                    f"stored secret (stage `{stage.decl.key}`).",
                ))  # fmt: skip
                continue
            if host is None or (key, host) == stage_route:
                continue  # the stage's own key and host: nothing is added
            if host != stage_route[1] and not any(host_matches(p, host) for p in ceiling):
                found.append(_key_finding(
                    "HOST_NOT_GRANTABLE", "ceiling", roster_source(stage)[0],
                    f"`{host}` cannot be granted: `ceiling` ({what}).",
                ))  # fmt: skip
            sends.append((key, host, str(ref), f"subagents/roster:{use}"))
        return found


_CELL_CODES = ("GUARANTEE_ABSENT", "CELL_NOT_QUALIFIED", "CELL_NOT_STABLE", "EXPERIENCE_MISSING")


class KeysPerProvider:
    """10, 7.3 check 2, phase `cells`: a stage's needs on its model provider's cells. Its clauses
    are registered as their cells are `qualified` (the build order): `network_allow_list` and
    `keys_outside` by MCB-30. The clause on `sandbox_isolation` waits for its cell (MCB-29)."""

    name = "keys_per_provider"
    owner = OWNER
    phase: ClassVar[Literal["cells"]] = "cells"
    codes = _CELL_CODES

    def lookup_keys(self, document: Mapping[str, object], world: CompileWorld) -> Sequence[str]:
        return ()

    def run(
        self, stage: ResolvedStage, cells: ProviderCells, where: JsonPointer, world: CompileWorld
    ) -> Sequence[DraftFinding]:
        if not stage.opens_session:
            return ()
        needs: dict[str, str] = {}
        grants = _value(stage, "grants")
        secrets = grants.get("secrets") if isinstance(grants, Mapping) else None
        if secrets or _names_a_key(stage, world):
            needs["keys_outside"] = "keep keys outside the agent"
        if str(_value(stage, "network") or "locked") == "networked":
            needs["network_allow_list"] = "reach only granted hosts"
        findings = []
        for key, need in needs.items():
            found = judge_cell(
                read_cell(cells, key), where, stage.address, cells.provider, need, stage.where
            )
            if found:
                findings.append(found)
        return findings


def _names_a_key(stage: ResolvedStage, world: CompileWorld) -> bool:
    """The stage's model names a `key`, or an MCP server of its capabilities names a header."""
    refs = [_value(stage, "model")]
    capabilities = _value(stage, "capabilities")
    if isinstance(capabilities, (list, tuple)):
        refs += list(capabilities)
    for ref in refs:
        if not isinstance(ref, str):
            continue
        item = world_item(world, Ref(ref))
        if item is not None and (item.body.get("key") or item.body.get("headers")):
            return True
    return False
