"""`SecretStorePort` over section 8's functions and reads (10, 7.5)."""

from __future__ import annotations

import base64
import json
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Literal, cast
from uuid import UUID

import asyncpg

from mission_control.adapters.postgres.scope import LoginPool, Scope
from mission_control.adapters.postgres.wrappers import functions, reads
from mission_control.application.ports.blob_custody_port import BlobScope
from mission_control.application.ports.secret_store_port import (
    SecretLine,
    SecretRefused,
    StoredSecret,
)
from mission_control.domain.launch.launch_ids import audit_row_id_for
from mission_control.domain.surface.edge_types import CallContext, JsonValue
from mission_control.domain.surface.surface_generator import to_json

_CODES = {"MCA01", "MCA02", "MCA03"}


@contextmanager
def _guards() -> Iterator[None]:
    try:
        yield
    except asyncpg.PostgresError as error:
        if getattr(error, "sqlstate", None) not in _CODES:
            raise
        try:
            detail = json.loads(error.detail or "{}")
        except ValueError:
            detail = {}
        raise SecretRefused(str(error.message), detail.get("reason"), detail) from error


def _scope(scope: BlobScope | CallContext) -> Scope:
    if isinstance(scope, CallContext):
        return Scope(scope.tenant, scope.application)
    return Scope(scope.tenant, scope.application)


def _audit(call: CallContext) -> tuple[str, UUID, UUID, JsonValue, JsonValue, str]:
    """An act's six audit fields, as the contract's functions take them, the operation's name
    first."""
    operation = call.operation_name()
    return (
        operation,
        audit_row_id_for(call.tenant, operation, call.request_id),
        call.subject,
        to_json(call.actor_chain),
        to_json(call.authority),
        call.request_id,
    )


def _state(text: str) -> Literal["active", "archived"]:
    return "archived" if text == "archived" else "active"


class PostgresSecretStore:
    def __init__(self, pool: LoginPool) -> None:
        self.pool = pool

    async def put(
        self, call: CallContext, name: str, sealed: bytes, key_id: str, hosts: Sequence[str]
    ) -> bool:
        with _guards():
            result = await functions.put_secret(
                self.pool, _scope(call), call.tenant, name, sealed, key_id, list(hosts),
                *_audit(call),
            )  # fmt: skip
        return bool(cast(Mapping[str, object], result).get("created"))

    async def archive(self, call: CallContext, name: str) -> None:
        with _guards():
            await functions.archive_secret(
                self.pool, _scope(call), call.tenant, name,
                *_audit(call),
            )  # fmt: skip

    async def read(self, scope: BlobScope, names: Sequence[str]) -> Mapping[str, StoredSecret]:
        if not names:
            return {}
        with _guards():
            result = await functions.read_secrets(
                self.pool, _scope(scope), scope.tenant, list(names)
            )
        rows = cast(Mapping[str, Mapping[str, object]], result or {})
        found = {}
        for name, row in rows.items():
            sealed = row.get("sealed")
            key_id = row.get("key_id")
            hosts = row.get("hosts")
            found[name] = StoredSecret(
                name,
                _state(str(row.get("state"))),
                tuple(str(h) for h in hosts) if isinstance(hosts, list) else (),
                base64.b64decode(sealed) if isinstance(sealed, str) else None,
                key_id if isinstance(key_id, str) else None,
            )
        return found

    async def lines(
        self, scope: BlobScope, after: str = "", limit: int = 100
    ) -> tuple[SecretLine, ...]:
        rows = await reads.list_secrets(self.pool, _scope(scope), scope.tenant, after, limit)
        return tuple(
            SecretLine(row.name, _state(row.state), tuple(row.hosts), row.changed_at)
            for row in rows
        )

    async def ceiling(self, scope: BlobScope) -> tuple[str, ...]:
        rows = await reads.show_host_ceiling(self.pool, _scope(scope), scope.tenant)
        return tuple(rows[0].hosts) if rows else ("*",)

    async def set_ceiling(self, call: CallContext, hosts: Sequence[str]) -> None:
        with _guards():
            await functions.set_host_ceiling(
                self.pool, _scope(call), call.tenant, list(hosts),
                *_audit(call),
            )  # fmt: skip
