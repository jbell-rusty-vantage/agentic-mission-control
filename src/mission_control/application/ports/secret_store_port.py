"""The Secrets module's store (10, 7.5): a tenant's sealed secrets and its host ceiling."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

from mission_control.application.ports.blob_custody_port import BlobScope as Scope
from mission_control.domain.surface.edge_types import CallContext


@dataclass(frozen=True)
class StoredSecret:
    name: str
    state: Literal["active", "archived"]
    hosts: tuple[str, ...]
    sealed: bytes | None  # the encrypted value; None once archived
    key_id: str | None


@dataclass(frozen=True)
class SecretLine:  # what `list_secrets` shows; never a value
    name: str
    state: Literal["active", "archived"]
    hosts: tuple[str, ...]
    changed_at: datetime


class SecretRefused(Exception):
    """A guard of section 8 refused: `SECRET_INVALID`, `SECRET_NOT_FOUND` or
    `HOST_CEILING_INVALID`, with its reason; never a value."""

    def __init__(self, code: str, reason: str | None, detail: Mapping[str, object]) -> None:
        super().__init__(code)
        self.code = code
        self.reason = reason
        self.detail = dict(detail)


class CipherFailed(Exception):
    """The key's id is not the key file's, or the sealed bytes do not authenticate."""


class SecretCipher(Protocol):  # `adapters/secret_store/value_cipher.py`'s ValueCipher
    def seal(self, scope: Scope, name: str, value: str) -> tuple[bytes, str]: ...

    def open(self, scope: Scope, name: str, sealed: bytes, key_id: str) -> str: ...


class SecretStorePort(Protocol):
    async def put(
        self, call: CallContext, name: str, sealed: bytes, key_id: str, hosts: Sequence[str]
    ) -> bool: ...  # True when the name is new

    async def archive(self, call: CallContext, name: str) -> None: ...

    async def read(self, scope: Scope, names: Sequence[str]) -> Mapping[str, StoredSecret]: ...

    async def lines(
        self, scope: Scope, after: str = "", limit: int = 100
    ) -> tuple[SecretLine, ...]: ...

    async def ceiling(self, scope: Scope) -> tuple[str, ...]: ...  # ("*",) when no row

    async def set_ceiling(self, call: CallContext, hosts: Sequence[str]) -> None: ...
