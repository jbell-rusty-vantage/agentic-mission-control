"""`ContractSandbox`: the one Deep Agents backend for every sandbox provider (10, 7.10).

Deep Agents derives `ls`, `read`, `write`, `edit`, `delete`, `grep` and `glob` from `execute`,
`upload_files` and `download_files`, by running `python3` and a POSIX shell inside the sandbox.

The session's file tools address paths from `/`. A path whose first folder is one the sandbox
holds as itself (`/workspace`, `/inputs`, `/skills`, `/tmp` and the system's folders) is that
folder; any other path, such as `/report.md`, is the session's own file and lives under
`/workspace` (lead's reading, recorded in OWNER-QUESTIONS: the workspace is what a snapshot keeps,
R-10-54, and the sandbox's user can write nowhere else). `execute` runs in `/workspace`, so
`cat report.md` reads the file the tools call `/report.md`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import Any

from deepagents.backends.protocol import (
    ExecuteResponse,
    FileDownloadResponse,
    FileUploadResponse,
)
from deepagents.backends.sandbox import BaseSandbox

from mission_control.application.ports.provider_port import ProviderRefused
from mission_control.application.ports.sandbox_provisioner_port import SandboxGone, SandboxHandle
from mission_control.domain.sandbox.sandbox_rules import DEFAULT_COMMAND_SECONDS, WORKSPACE

REAL_ROOTS = frozenset(
    {
        "workspace", "inputs", "skills", "large_tool_results", "conversation_history", "blobs",
        "tmp", "etc", "usr", "bin", "sbin", "lib", "lib64", "opt", "var", "home", "root", "proc",
        "sys", "dev", "run", "srv", "mnt",
    }
)  # fmt: skip


def real_path(path: str) -> str:
    """The sandbox's path of a file tool's path."""
    if not path.startswith("/"):
        return path
    first = path.lstrip("/").split("/", 1)[0]
    if not first:
        return WORKSPACE
    return path if first in REAL_ROOTS else WORKSPACE + path


def tool_path(path: str) -> str:
    """The file tools' path of a sandbox path under the workspace."""
    if path == WORKSPACE:
        return "/"
    if path.startswith(WORKSPACE + "/"):
        rest = path[len(WORKSPACE) :]
        first = rest.lstrip("/").split("/", 1)[0]
        return path if first in REAL_ROOTS else rest
    return path


class ContractSandbox(BaseSandbox):
    enable_capture_offload = False

    def __init__(self, handle: SandboxHandle) -> None:
        self.handle = handle

    @property
    def id(self) -> str:
        return self.handle.ref.id

    def execute(self, command: str, *, timeout: int | None = None) -> ExecuteResponse:
        try:
            r = self.handle.run(command, timeout=timeout or DEFAULT_COMMAND_SECONDS)
        except SandboxGone as error:
            raise ProviderRefused("SANDBOX_UNAVAILABLE", "lost") from error
        return ExecuteResponse(output=r.output, exit_code=r.exit_code, truncated=r.truncated)

    def upload_files(self, files: list[tuple[str, bytes]]) -> list[FileUploadResponse]:
        try:
            errors = self.handle.put_files([(real_path(p), data) for p, data in files])
        except SandboxGone as error:
            raise ProviderRefused("SANDBOX_UNAVAILABLE", "lost") from error
        return [
            FileUploadResponse(path=p, error=e) for (p, _), e in zip(files, errors, strict=True)
        ]

    def download_files(self, paths: list[str]) -> list[FileDownloadResponse]:
        try:
            got = self.handle.get_files([real_path(p) for p in paths])
        except SandboxGone as error:
            raise ProviderRefused("SANDBOX_UNAVAILABLE", "lost") from error
        return [
            FileDownloadResponse(path=p, content=f.content, error=f.error)
            for p, f in zip(paths, got, strict=True)
        ]

    # The derived tools take a path: each is given the sandbox's path, and paths it answers under
    # the workspace are given back as the tools name them.
    def ls(self, path: str) -> Any:
        return _back(super().ls(real_path(path)))

    async def als(self, path: str) -> Any:
        return _back(await super().als(real_path(path)))

    def read(self, file_path: str, *args: Any, **kwargs: Any) -> Any:
        return super().read(real_path(file_path), *args, **kwargs)

    async def aread(self, file_path: str, *args: Any, **kwargs: Any) -> Any:
        return await super().aread(real_path(file_path), *args, **kwargs)

    def write(self, file_path: str, content: str) -> Any:
        return _back(super().write(real_path(file_path), content))

    async def awrite(self, file_path: str, content: str) -> Any:
        return _back(await super().awrite(real_path(file_path), content))

    def edit(self, file_path: str, *args: Any, **kwargs: Any) -> Any:
        return _back(super().edit(real_path(file_path), *args, **kwargs))

    async def aedit(self, file_path: str, *args: Any, **kwargs: Any) -> Any:
        return _back(await super().aedit(real_path(file_path), *args, **kwargs))

    def delete(self, file_path: str) -> Any:
        return super().delete(real_path(file_path))

    def grep(self, pattern: str, path: str | None = None, *args: Any, **kwargs: Any) -> Any:
        return _back(super().grep(pattern, real_path(path or "/"), *args, **kwargs))

    async def agrep(self, pattern: str, path: str | None = None, *args: Any, **kwargs: Any) -> Any:
        return _back(await super().agrep(pattern, real_path(path or "/"), *args, **kwargs))

    def glob(self, pattern: str, path: str | None = None) -> Any:
        return _back(super().glob(pattern, real_path(path or "/")))

    async def aglob(self, pattern: str, path: str | None = None) -> Any:
        return _back(await super().aglob(pattern, real_path(path or "/")))


def _back(result: Any) -> Any:
    """Name the paths of a result as the file tools name them."""
    try:
        if hasattr(result, "path") and isinstance(result.path, str):
            result = replace(result, path=tool_path(result.path))
    except TypeError:
        pass
    for field in ("entries", "matches", "files"):
        items = getattr(result, field, None)
        if isinstance(items, list):
            mapped: list[Any] = []
            for item in items:
                if isinstance(item, dict) and isinstance(item.get("path"), str):
                    item = {**item, "path": tool_path(item["path"])}
                elif isinstance(item, str):
                    item = tool_path(item)
                mapped.append(item)
            try:
                result = replace(result, **{field: mapped})
            except TypeError:
                setattr(result, field, mapped)
    return result


def sandbox_files(handle: Any, root: str = WORKSPACE) -> Sequence[tuple[str, int]]:
    """Every regular file under `root`, as (the tools' path, size)."""
    return [(tool_path(p), size) for p, size in handle.list_files(root)]
