"""The sandbox contract: a sandbox provider's adapter, a live sandbox, and the rows (10, 7.6)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.engine.unit_wire import UnitRef
from mission_control.domain.sandbox.sandbox_configuration import SandboxConfig
from mission_control.domain.sandbox.sandbox_rules import (
    Recipe,
    SandboxRef,
    SandboxSpec,
    SandboxState,
)
from mission_control.domain.surface.edge_types import TenantId


@dataclass(frozen=True)
class CommandResult:
    output: str
    exit_code: int | None
    truncated: bool


FileError = Literal["file_not_found", "is_directory", "permission_denied", "invalid_path"]


@dataclass(frozen=True)
class FileOut:
    path: str
    content: bytes | None
    error: FileError | None


class SandboxHandle(Protocol):
    """One live sandbox. Its methods block; a caller on the event loop runs them in a thread."""

    ref: SandboxRef

    def run(self, command: str, *, timeout: int) -> CommandResult: ...
    def put_files(self, files: Sequence[tuple[str, bytes]]) -> Sequence[FileError | None]: ...
    def get_files(self, paths: Sequence[str]) -> Sequence[FileOut]: ...


@dataclass(frozen=True)
class ExitAccess:
    proxy_url: str
    container: str
    bundle_pem: bytes
    authority_pem: bytes


class RecipeFailed(Exception):
    def __init__(self, index: int, tail: str) -> None:
        super().__init__(index, tail)
        self.index, self.tail = index, tail


class ArchiveTooLarge(Exception): ...


class SandboxGone(Exception): ...


class SandboxProvider(Protocol):
    key: str

    async def find(
        self, tenant: TenantId, ref: SandboxRef
    ) -> Literal["running", "stopped"] | None: ...
    async def prepared(self, tenant: TenantId, recipe_hash: Hash) -> str | None: ...
    async def prepare(
        self, tenant: TenantId, recipe: Recipe, recipe_hash: Hash, build: str
    ) -> str: ...
    async def start(
        self, spec: SandboxSpec, prepared: str, exit_access: ExitAccess | None
    ) -> str | None: ...
    async def stop(self, tenant: TenantId, ref: SandboxRef) -> None: ...
    async def resume(self, tenant: TenantId, ref: SandboxRef) -> str | None: ...
    async def release(self, tenant: TenantId, ref: SandboxRef) -> None: ...
    async def running(self, tenant: TenantId) -> tuple[str, ...]: ...
    def handle(self, tenant: TenantId, ref: SandboxRef) -> SandboxHandle: ...
    async def archive(self, tenant: TenantId, ref: SandboxRef, limit: int) -> bytes: ...
    async def unpack(self, tenant: TenantId, ref: SandboxRef, archive: bytes) -> None: ...


@dataclass(frozen=True)
class SandboxRow:
    id: str
    provider: str
    state: SandboxState


class SandboxRows(Protocol):
    """Section 8's `sandbox` rows, written only through the contract's functions."""

    async def claim(self, tenant: TenantId, application: str, ref: SandboxRef, run_id: str,
                    address: str, attempt: int, recipe_hash: Hash, size: str, network: str,
                    hosts: Sequence[str], grants: object) -> SandboxRow: ...  # fmt: skip
    async def set_state(self, tenant: TenantId, application: str, sandbox: str, state: SandboxState,
                        address: str | None = None) -> None: ...  # fmt: skip
    async def of_attempt(self, tenant: TenantId, application: str, run_id: str, address: str,
                         attempt: int) -> SandboxRow | None: ...  # fmt: skip
    async def orphans(
        self, tenant: TenantId, application: str, limit: int
    ) -> Sequence[SandboxRow]: ...
    async def known(
        self, tenant: TenantId, application: str, ids: Sequence[str]
    ) -> Sequence[SandboxRow]: ...
    async def holds_tenant(self, tenant: TenantId, application: str) -> bool: ...


class SandboxProvisionerPort(Protocol):
    """What 06's session activities are given (10, 7.6): A2 `provide`, A4's release and sweep."""

    def ref_of(self, unit: UnitRef, provider: str) -> SandboxRef: ...
    async def provide(self, unit: UnitRef, sandbox: SandboxConfig) -> SandboxRef: ...
    async def release_attempt(self, unit: UnitRef) -> None: ...
    async def sweep_sandboxes(
        self, tenant: TenantId, application: str, rows: int, listed: bool
    ) -> int: ...
