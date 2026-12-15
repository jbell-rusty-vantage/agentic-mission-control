"""A stage's schema workspace: a scoped slice of a database contract's schema workspace.

Asked for by the owner on 2026-12-14.

Pure. A stage asks for it with `environment.sandbox.schema_workspace: {scope, mode}`:

- `scope` names one of the installation's schema scopes (`workspace-scopes/<scope>.json` of the
  database contract checkout that `MC_SCHEMA_WORKSPACE_DIR` names). The compile refuses a scope the
  installation has not (`SANDBOX_INVALID`, `unknown_schema_scope`).
- `mode: auto` (the default) places the slice's files in the sandbox under `SCHEMA_ROOT` before the
  stage's first turn. `mode: tool` places nothing at the start and gives the agent the tool
  `schema_workspace`, which places the same files when the agent calls it.

The seal cuts the slice once, keeps its bundle in custody and writes the bundle's digest into the
stage's sealed configuration, so the approval binds the exact bytes the agent reads; the work
process reads them back by digest and never reads the contract checkout itself.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Literal, cast

from mission_control.domain.engine.canonical_json import Hash

SchemaMode = Literal["auto", "tool"]
MODES: tuple[SchemaMode, ...] = ("auto", "tool")
SCOPE_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,63}$"
# Under /inputs, so the slice is neither the session's workspace nor one of its collected outputs;
# a binding's name cannot begin with `_`, so no delivered input shares the folder.
SCHEMA_ROOT = "/inputs/_schema"
TOOL_NAME = "schema_workspace"
# The contract's cutter names its bundle `<contract>-schema-workspace-bundle/1`.
BUNDLE_FORMAT = re.compile(r"[a-z0-9][a-z0-9-]*-schema-workspace-bundle/1")
_OMIT = {"canonical_default": True, "omit_default": True}
_installation: dict[str, frozenset[str]] = {"scopes": frozenset()}


@dataclass(frozen=True)
class SchemaWorkspace:
    scope: str
    mode: SchemaMode = "auto"
    # Written by the seal: the bundle in custody and what the bundle says it is.
    bundle: Hash | None = field(default=None, metadata=_OMIT)
    files: int = field(default=0, metadata=_OMIT)
    contract: str = field(default="", metadata=_OMIT)
    fingerprint: str = field(default="", metadata=_OMIT)


def use_schema_scopes(scopes: Iterable[str]) -> frozenset[str]:
    """Set once by the API at its start from `MC_SCHEMA_WORKSPACE_DIR` (the compile reads it)."""
    chosen = frozenset(s for s in scopes if re.fullmatch(SCOPE_PATTERN, s))
    _installation["scopes"] = chosen
    return chosen


def installation_schema_scopes() -> frozenset[str]:
    return _installation["scopes"]


def schema_setting(raw: object) -> SchemaWorkspace | None:
    """The setting as a stage's layers give it (the fragment's schema already checked its shape)."""
    if not isinstance(raw, Mapping):
        return None
    mode = raw.get("mode", "auto")
    return SchemaWorkspace(str(raw["scope"]), cast(SchemaMode, mode if mode in MODES else "auto"))


@dataclass(frozen=True)
class SchemaBundle:
    """What a bundle holds: its files by path under the workspace root, and its identity."""

    files: Mapping[str, str]
    contract: str
    fingerprint: str


def read_bundle(data: bytes) -> SchemaBundle:
    """Read a `<contract>-schema-workspace-bundle/1` document; ValueError when it is not one."""
    try:
        doc = json.loads(data)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("not_json") from error
    if not isinstance(doc, dict) or not BUNDLE_FORMAT.fullmatch(str(doc.get("format", ""))):
        raise ValueError("format")
    files = doc.get("files")
    if not isinstance(files, dict) or not files:
        raise ValueError("files")
    for path, content in files.items():
        parts = str(path).split("/")
        if (
            not isinstance(content, str)
            or not path
            or path.startswith("/")
            or "\\" in path
            or any(p in ("", ".", "..") for p in parts)
        ):
            raise ValueError("path")
    manifest = doc.get("manifest")
    build = manifest.get("build", {}) if isinstance(manifest, dict) else {}
    return SchemaBundle(
        {str(p): str(c) for p, c in sorted(files.items())},
        str(build.get("contract_version", "")),
        str(build.get("workspace_fingerprint", "")),
    )


def sandbox_paths(bundle: SchemaBundle) -> dict[str, str]:
    """The bundle's files at their sandbox paths."""
    return {f"{SCHEMA_ROOT}/{path}": content for path, content in bundle.files.items()}


def schema_lines(workspace: SchemaWorkspace | None, address: str) -> tuple[str, ...]:
    """The plan's sentence for the stage's schema workspace."""
    if workspace is None:
        return ()
    what = f"the schema workspace scope `{workspace.scope}`" + (
        f" ({workspace.files} files, contract {workspace.contract}, "
        f"fingerprint {workspace.fingerprint}, bundle {workspace.bundle})"
        if workspace.bundle
        else ""
    )
    if workspace.mode == "tool":
        return (
            f"Stage `{address}` may place {what} in its sandbox under `{SCHEMA_ROOT}` by calling "
            f"`{TOOL_NAME}`.",
        )
    return (f"Stage `{address}` receives {what} in its sandbox under `{SCHEMA_ROOT}`.",)


def schema_note(workspace: SchemaWorkspace, placed: bool) -> str:
    """The note the session opens with, so the agent knows where the slice is."""
    head = (
        f"The schema workspace, scope `{workspace.scope}` (contract "
        f"{workspace.contract or 'unknown'}, fingerprint {workspace.fingerprint or 'unknown'})"
    )
    guide = (
        f"Start at {SCHEMA_ROOT}/START_HERE.md and {SCHEMA_ROOT}/manifest.json; search "
        f"{SCHEMA_ROOT}/search/index.json with grep instead of listing the tree, then read a "
        "domain page before a relation page. It describes the schema; it is not data."
    )
    if placed:
        return f"{head}, is in your sandbox under {SCHEMA_ROOT}. {guide}"
    return (
        f"{head} is available: call the tool `{TOOL_NAME}` to place it under {SCHEMA_ROOT}. "
        f"Then: {guide}"
    )
