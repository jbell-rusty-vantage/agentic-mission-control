"""The stage's schema workspace in its sandbox (domain/sandbox/schema_workspace.py).

The files come only from custody, by the digest the seal wrote into the stage's configuration
(SD-147); `read_input` refuses `INPUT_LOST` when the bytes are gone or are not that digest. A
configuration that asks for a schema workspace but carries no digest was not sealed by a seal that
cut one (a planned subgraph's stage, or a configuration from before this version): it is refused,
never cut here.
"""

from __future__ import annotations

import json
from uuid import UUID

from langchain_core.tools import StructuredTool, ToolException

from mission_control.application.ports.blob_custody_port import BlobBytes
from mission_control.application.ports.provider_port import ProviderRefused
from mission_control.domain.agents.agent_configuration import EffectiveAgentConfig
from mission_control.domain.sandbox.schema_workspace import (
    SCHEMA_ROOT,
    TOOL_NAME,
    SchemaWorkspace,
    read_bundle,
    sandbox_paths,
)

from .delivery import read_input
from .run_context import CURRENT_RUN
from .session_files import backend_of, place_files


def stage_schema(cfg: object) -> SchemaWorkspace | None:
    """The schema workspace a configuration asks for, or None."""
    if not isinstance(cfg, EffectiveAgentConfig) or cfg.sandbox is None:
        return None
    return cfg.sandbox.schema_workspace


async def schema_files(
    custody: BlobBytes, tenant: UUID, workspace: SchemaWorkspace
) -> dict[str, dict[str, str]]:
    """The sealed slice's files at their sandbox paths, as the session's file data."""
    if workspace.bundle is None:
        raise ProviderRefused("CONFIGURATION_CHANGED", "composition")
    try:
        bundle = read_bundle(await read_input(custody, tenant, workspace.bundle))
    except ValueError as error:
        raise ProviderRefused("INPUT_LOST", "digest") from error
    return {
        path: {"content": content, "encoding": "utf-8"}
        for path, content in sandbox_paths(bundle).items()
    }


async def schema_workspace() -> str:
    """Place this stage's schema workspace in the sandbox under /inputs/_schema and
    say where it is. Calling it again places the same files again."""
    run = CURRENT_RUN.get()
    workspace = stage_schema(run.cfg)
    if workspace is None or workspace.mode != "tool":
        raise ToolException("This stage has no schema workspace to place.")
    backend = backend_of(run.spec.native)
    if backend is None:
        raise ToolException("This session has no sandbox to place the schema workspace in.")
    files = await schema_files(run.custody, run.spec.unit.tenant, workspace)
    await place_files(backend, files)
    return json.dumps(
        {
            "placed": SCHEMA_ROOT,
            "scope": workspace.scope,
            "files": len(files),
            "contract": workspace.contract,
            "fingerprint": workspace.fingerprint,
            "start": [f"{SCHEMA_ROOT}/START_HERE.md", f"{SCHEMA_ROOT}/manifest.json"],
            "search": f"{SCHEMA_ROOT}/search/index.json",
        }
    )


def schema_workspace_tool() -> StructuredTool:
    return StructuredTool.from_function(
        coroutine=schema_workspace, name=TOOL_NAME, handle_tool_error=True
    )
