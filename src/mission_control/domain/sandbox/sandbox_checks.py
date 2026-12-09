"""The check `sandbox_rules` and 10's codes (10, 7.3).

Pure. For each stage that opens a session it judges the stage's effective sandbox: a recipe the
installation names, a sandbox provider of the table, each ability the stage needs at a qualified
cell, and the rules of a locked sandbox. The clauses on secrets, the ceiling and Mission
Control's own hosts read MCB-28's store and are MCB-28's and MCB-30's.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import ClassVar, Literal

from mission_control.domain.engine.compiler.compile_types import (
    CodeEntry,
    CompileWorld,
    ResolvedGraph,
    ResolvedStage,
)
from mission_control.domain.engine.compiler.findings import DraftFinding, Remedy
from mission_control.domain.engine.compiler.manifest_pointer import join
from mission_control.domain.sandbox.sandbox_configuration import DEFAULT_PROVIDER, stage_recipe
from mission_control.domain.sandbox.sandbox_provider_table import judge_ability, sandbox_providers
from mission_control.domain.sandbox.sandbox_rules import OWNER, RESERVED_ENV, size_within

SANDBOX_CODES = (
    CodeEntry(
        "SANDBOX_INVALID",
        "refusal",
        OWNER,
        ("no_recipe", "unknown_recipe", "locked_with_grants", "secret_twice", "reserved_env"),
        "fixable",
        False,
        "A sandbox is built from a recipe the installation knows, and a locked sandbox reaches "
        "nothing.",
        "Give a recipe, or remove the key named.",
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
        "The owner stores its key with `put_secret`.",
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
_ENTRIES = {entry.code: entry for entry in SANDBOX_CODES}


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
    )

    def __init__(self, default_provider: str = DEFAULT_PROVIDER) -> None:
        self.default_provider = default_provider

    def lookup_keys(self, document: Mapping[str, object], world: CompileWorld) -> Sequence[str]:
        return ()

    def run(self, graph: ResolvedGraph, world: CompileWorld) -> Sequence[DraftFinding]:
        findings: list[DraftFinding] = []
        for stage in graph.stages.values():
            if stage.opens_session:
                findings.extend(self.judge(stage))
        return findings

    def judge(self, stage: ResolvedStage) -> list[DraftFinding]:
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
        key = str(_value(stage, "sandbox_provider") or self.default_provider)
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
