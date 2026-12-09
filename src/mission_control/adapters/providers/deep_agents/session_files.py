"""A session's files, wherever its backend keeps them (10, 7.10).

On a sandbox the files are in the sandbox and the graph's `files` channel stays empty: a file is
read through the backend's `download_files` and placed with `upload_files`. A configuration sealed
before 1.6.55 has no sandbox and keeps its files in the state backend's channel.
"""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Mapping
from typing import Any

from mission_control.application.ports.provider_port import ProviderRefused

from .run_context import RunContext
from .sandbox_backend import ContractSandbox, sandbox_files


def backend_of(native: object) -> ContractSandbox | None:
    backend = getattr(native, "__dict__", {}).get("mc_backend")
    return backend if isinstance(backend, ContractSandbox) else None


def file_data(raw: bytes) -> dict[str, str]:
    try:
        return {"content": raw.decode(), "encoding": "utf-8"}
    except UnicodeDecodeError:
        return {"content": base64.b64encode(raw).decode(), "encoding": "base64"}


def raw_of(file: Mapping[str, Any]) -> bytes:
    content = file["content"]
    if file.get("encoding") == "base64":
        return base64.b64decode(content)
    return content.encode() if isinstance(content, str) else "\n".join(content).encode()


async def session_file(run: RunContext, state: Mapping[str, Any], path: object) -> Any:
    """The file data the session holds at `path`, or None."""
    if not isinstance(path, str):
        return None
    backend = backend_of(run.spec.native)
    if backend is None:
        return state.get("files", {}).get(path)
    got = (await backend.adownload_files([path]))[0]
    return file_data(got.content) if got.content is not None else None


async def place_files(backend: ContractSandbox, files: Mapping[str, Mapping[str, Any]]) -> None:
    """Put file data into the sandbox; a file the sandbox refuses is a defect of the plan."""
    if not files:
        return
    answers = await backend.aupload_files([(path, raw_of(f)) for path, f in files.items()])
    refused = [a.path for a in answers if a.error]
    if refused:
        error = ProviderRefused("SANDBOX_UNAVAILABLE", "lost")
        error.add_note(f"files not placed: {refused[:5]}")
        raise error


async def workspace_files(backend: ContractSandbox) -> dict[str, dict[str, str]]:
    """Every file of the sandbox's workspace, by the tools' path."""
    listed = await asyncio.to_thread(sandbox_files, backend.handle)
    paths = [path for path, _ in listed]
    got = await backend.adownload_files(paths) if paths else []
    return {f.path: file_data(f.content) for f in got if f.content is not None}
