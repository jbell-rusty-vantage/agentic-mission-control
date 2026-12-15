"""Place the sealed guide and save unabridged Firecrawl responses before tool offload."""

from __future__ import annotations

import asyncio
import json
import shlex
from collections.abc import Mapping, Sequence
from contextvars import ContextVar
from urllib.parse import urlsplit

from mission_control.application.ports.provider_port import ProviderRefused
from mission_control.application.ports.sandbox_provisioner_port import SandboxGone
from mission_control.domain.engine.canonical_json import hash_bytes, hash_canonical, write_canonical
from mission_control.domain.sandbox.research_workspace import (
    GUIDE_PATH,
    WorkspaceLayout,
    stage_layout,
)

from .run_context import CURRENT_RUN
from .sandbox_backend import ContractSandbox
from .session_files import backend_of

# The enclosing tool middleware supplies the id, including for parallel child graphs.
TOOL_CALL_ID: ContextVar[str | None] = ContextVar("workspace_call_id", default=None)


async def check_tools(backend: ContractSandbox | None, names: tuple[str, ...]) -> str:
    """Resolve executables as the actual runtime user, even on a cached image."""
    if backend is None:
        raise ProviderRefused("CONFIGURATION_CHANGED", "sandbox")
    script = (
        "import json, shutil, sys; print(json.dumps([shutil.which(name) for name in sys.argv[1:]]))"
    )
    command = shlex.join(["python3", "-I", "-c", script, *names])
    result = await asyncio.to_thread(backend.execute, command, timeout=15)
    if result.exit_code or result.truncated:
        raise ProviderRefused("SANDBOX_UNAVAILABLE", "runtime_probe")
    try:
        paths = json.loads(result.output)
    except ValueError as error:
        raise ProviderRefused("SANDBOX_UNAVAILABLE", "runtime_probe") from error
    if not isinstance(paths, list) or len(paths) != len(names):
        raise ProviderRefused("SANDBOX_UNAVAILABLE", "runtime_probe")
    if not all(isinstance(path, str) and path.startswith("/") for path in paths):
        missing = [name for name, path in zip(names, paths, strict=True) if not path]
        refusal = ProviderRefused("SANDBOX_UNAVAILABLE", "required_tool")
        refusal.add_note("Missing executables: " + ", ".join(missing))
        raise refusal
    return "Verified sandbox executables: " + ", ".join(names) + "."


async def _place(
    backend: ContractSandbox | None,
    directories: Sequence[str],
    files: Sequence[tuple[str, bytes]],
) -> None:
    place = getattr(backend.handle, "place_layout", None) if backend is not None else None
    if place is None:
        raise ProviderRefused("CONFIGURATION_CHANGED", "workspace_layout")
    try:
        await asyncio.to_thread(place, directories, files)
    except (SandboxGone, RuntimeError, OSError, ValueError) as error:
        raise ProviderRefused("SANDBOX_UNAVAILABLE", "workspace_layout") from error


async def place_layout(backend: ContractSandbox | None, layout: WorkspaceLayout) -> None:
    """Create the session guide once. A different existing guide is a collision."""
    await _place(backend, layout.directories, [(GUIDE_PATH.lstrip("/"), layout.guide.encode())])


def _source_url(arguments: Mapping[str, object]) -> str | None:
    # Requested URLs may carry private tokens. Keep the origin and path in the receipt.
    try:
        url = urlsplit(str(arguments.get("url", "")))
        if url.scheme in ("http", "https") and url.hostname:
            return f"{url.scheme}://{url.hostname}{url.path}"
    except ValueError:
        pass
    return None


async def save_firecrawl(
    server: str, tool: str, arguments: Mapping[str, object], result: str
) -> str | None:
    """Persist the successful MCP text as received, with an independent per-call receipt."""
    run = CURRENT_RUN.get(None)
    if server != "firecrawl" or run is None:
        return None
    layout = stage_layout(run.cfg)
    if not layout or not layout.save_firecrawl:
        return None
    call_id = TOOL_CALL_ID.get()
    if not call_id:
        raise ProviderRefused("CONFIGURATION_CHANGED", "workspace_call_id")
    data = result.encode()
    unit = run.spec.unit
    identity = {
        "run": str(unit.run_id),
        "stage": unit.address,
        "attempt": unit.attempt,
        "session": run.spec.session,
        "call_id": call_id,
        "tool": tool,
    }
    key = hash_canonical(identity).split(":")[1]
    path = f"firecrawl/.artifacts/{key}.txt"
    receipt = write_canonical(
        {
            **identity,
            "url": _source_url(arguments),
            "path": "/workspace/" + path,
            "sha256": hash_bytes(data),
            "size": len(data),
        }
    )
    await _place(backend_of(run.spec.native), (), [(path, data), (f"ledger/{key}.json", receipt)])
    return "/workspace/" + path
