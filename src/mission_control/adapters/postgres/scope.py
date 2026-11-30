"""The tenant scope of a database call (01, 7.7 and A7).

The convention every generated wrapper keeps: a transaction is bound to one tenant by
`set_config('mc.tenant_id', <tenant>, true)`, for the transaction only, and by nothing else
(R-01-25, R-01-26). Only this file names that setting. A generated wrapper calls exactly one of
`call_function`, `run_read` and `call_installation_function`; a handler passes `scope_of(call)`.

The statements here are the only SQL text in `mission_control` outside the generated wrappers. A
function's name is a constant the wrapper passes, held to `^[a-z][a-z0-9_]{0,62}$`, and each
argument is one numbered parameter: no value is ever part of the text.

`AsyncpgLoginPool` is the pool of one login a process holds (`PROCESS_LOGINS`, 7.8). It connects
lazily, so building it opens nothing, and it turns a database that cannot be reached into
`StoreUnavailable("database")` (A7, the table of faults).

The helpers below the line `Waiting with their callers` are today's, kept for the files on the
waiting list that still call them; each goes with its last caller.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

import asyncpg
import asyncpg.exceptions as pg_errors

from mission_control.application.ports.faults import StoreUnavailable
from mission_control.contracts.identities import RequestScope, parse_request_scope
from mission_control.domain.surface.edge_types import CallContext, TenantId

SCHEMA = "mission_control"

FUNCTION_NAME = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
ROLE_NAME = re.compile(r"^[a-z][a-z0-9_]{0,62}$")

# A7: a serialization failure or a deadlock is tried again, three tries in all (a starting value).
TRIES = 3
# How long a connection may take to open, and how long a call waits for one from the pool.
CONNECT_SECONDS = 5.0
ACQUIRE_SECONDS = 10.0
POOL_SIZE = 10

# A row of a named read: its columns by name. A value is what the driver gives (a UUID, a
# date-time, a decoded JSON value), so it is typed `Any`, which the generated row types narrow.
Row = Mapping[str, Any]

# A7, the table of faults: a database that cannot be reached, a connection refused or lost, too
# many connections, or a commit whose outcome is not known.
UNREACHABLE: tuple[type[BaseException], ...] = (
    OSError,
    TimeoutError,
    asyncpg.exceptions.PostgresConnectionError,
    asyncpg.exceptions.ConnectionDoesNotExistError,
    asyncpg.exceptions.TooManyConnectionsError,
    asyncpg.exceptions.CannotConnectNowError,
    asyncpg.exceptions.InvalidAuthorizationSpecificationError,
)
REPEATABLE: tuple[type[BaseException], ...] = (
    pg_errors.SerializationError,
    pg_errors.DeadlockDetectedError,
)


@dataclass(frozen=True)
class Scope:
    """What a wrapper needs to bind a transaction."""

    tenant: TenantId
    application: str


def scope_of(call: CallContext) -> Scope:
    """The scope of a call of the API process: its tenant, from the caller's principal row."""
    return Scope(tenant=call.tenant, application=call.application)


class LoginPool(Protocol):
    """The connections of one login."""

    login: str

    def acquire(self) -> AbstractAsyncContextManager[asyncpg.Connection]: ...


class AsyncpgLoginPool:
    """The pool of one login, opened on its first use. `role`, when given, is set on each new
    connection: the installer's pool acts as `mc_installation` (01, 7.9 step 4)."""

    def __init__(self, login: str, url: str, role: str | None = None) -> None:
        if role is not None and not ROLE_NAME.match(role):
            raise ValueError(f"{role!r} is not a role's name")
        self.login = login
        self._url = url
        self._role = role
        self._pool: asyncpg.Pool | None = None
        self._lock = asyncio.Lock()

    async def _set_up(self, connection: asyncpg.Connection) -> None:
        for name in ("json", "jsonb"):
            await connection.set_type_codec(
                name, encoder=json.dumps, decoder=json.loads, schema="pg_catalog"
            )
        if self._role is not None:
            await connection.execute(f'SET ROLE "{self._role}"')

    async def _open(self) -> asyncpg.Pool:
        async with self._lock:
            if self._pool is None:
                self._pool = await asyncpg.create_pool(
                    self._url,
                    min_size=0,
                    max_size=POOL_SIZE,
                    timeout=CONNECT_SECONDS,
                    init=self._set_up,
                )
            return self._pool

    @asynccontextmanager
    async def acquire(self) -> AsyncIterator[asyncpg.Connection]:
        pool = await self._open()
        async with pool.acquire(timeout=ACQUIRE_SECONDS) as connection:
            yield connection

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None


def _name(function: str) -> str:
    if not FUNCTION_NAME.match(function):
        raise ValueError(f"{function!r} is not a contract function's name")
    return function


def _call_text(function: str, count: int) -> str:
    parameters = ", ".join(f"${n}" for n in range(1, count + 1))
    return f"SELECT * FROM {SCHEMA}.{_name(function)}({parameters})"


def _value(function: str, rows: list[asyncpg.Record]) -> Any:
    """A function of one value gives one row of one column, named as the function: its value.
    A function that returns a table gives its rows."""
    if len(rows) == 1 and tuple(rows[0].keys()) == (function,):
        return rows[0][function]
    return [dict(row) for row in rows]


async def _transact[T](
    pool: LoginPool, body: Callable[[asyncpg.Connection], Awaitable[T]], readonly: bool
) -> T:
    """One transaction of the pool's login: tried again on a serialization failure or a deadlock,
    three tries in all; a database that cannot be reached is `StoreUnavailable("database")`."""
    for attempt in range(1, TRIES + 1):
        try:
            async with pool.acquire() as connection:
                async with connection.transaction(readonly=readonly):
                    return await body(connection)
        except REPEATABLE as error:
            if attempt == TRIES:
                raise StoreUnavailable("database") from error
        except UNREACHABLE as error:
            raise StoreUnavailable("database") from error
    raise AssertionError("unreachable")  # the loop returns or raises


async def _bind(connection: asyncpg.Connection, scope: Scope) -> None:
    await connection.execute("SELECT set_config('mc.tenant_id', $1, true)", str(scope.tenant))


async def call_function(pool: LoginPool, scope: Scope, function: str, args: tuple[Any, ...]) -> Any:
    """A contract function, in one transaction bound to the scope's tenant (A7)."""
    text = _call_text(function, len(args))

    async def body(connection: asyncpg.Connection) -> Any:
        await _bind(connection, scope)
        return _value(function, await connection.fetch(text, *args))

    return await _transact(pool, body, readonly=False)


async def run_read(pool: LoginPool, scope: Scope, read: str, params: tuple[Any, ...]) -> list[Row]:
    """A named read, in one read-only transaction bound to the scope's tenant (A7)."""

    async def body(connection: asyncpg.Connection) -> list[Row]:
        await _bind(connection, scope)
        return [dict(row) for row in await connection.fetch(read, *params)]

    return await _transact(pool, body, readonly=True)


async def call_installation_function(pool: LoginPool, function: str, args: tuple[Any, ...]) -> Any:
    """An installation-scoped function, in one transaction bound to no tenant (A7; R-01-27)."""
    text = _call_text(function, len(args))

    async def body(connection: asyncpg.Connection) -> Any:
        return _value(function, await connection.fetch(text, *args))

    return await _transact(pool, body, readonly=False)


# ------------------------------------------------------------- Waiting with their callers


def _require_transaction(connection: asyncpg.Connection) -> None:
    if not connection.is_in_transaction():
        raise RuntimeError("mission_control scope requires an explicit transaction")


async def apply_scope(
    connection: asyncpg.Connection, request_scope: str | RequestScope
) -> RequestScope:
    """Today's binding of three settings, for the callers on the waiting list."""
    scope = (
        request_scope
        if isinstance(request_scope, RequestScope)
        else parse_request_scope(request_scope)
    )
    _require_transaction(connection)
    await connection.execute(
        "SELECT set_config('mc.installation_id', $1, true), "
        "set_config('mc.application_id', $2, true), "
        "set_config('mc.tenant_id', $3, true)",
        str(scope.installation_id),
        scope.application_id,
        str(scope.tenant_id),
    )
    return scope


async def apply_catalog_scope(
    connection: asyncpg.Connection, installation_id: UUID, application_id: str
) -> None:
    """Today's catalog scope, for the callers on the waiting list."""
    _require_transaction(connection)
    await connection.execute(
        "SELECT set_config('mc.installation_id', $1, true), "
        "set_config('mc.application_id', $2, true), "
        "set_config('mc.tenant_id', '', true)",
        str(installation_id),
        application_id,
    )


def parse_catalog_scope(catalog_scope: str) -> tuple[UUID, str]:
    """Parse ``mc/{installation_uuid}/{application_id}/catalog``."""
    parts = catalog_scope.split("/")
    if len(parts) != 4 or parts[0] != "mc" or parts[3] != "catalog":
        raise ValueError("Mission Control catalog scope must be mc/{installation}/{app}/catalog")
    scope = parse_request_scope(f"mc/{parts[1]}/{parts[2]}/{parts[1]}")
    return scope.installation_id, scope.application_id


async def apply_actor(connection: asyncpg.Connection, actor_ref: str) -> None:
    if not actor_ref:
        raise ValueError("actor reference cannot be empty")
    _require_transaction(connection)
    await connection.execute("SELECT set_config('mc.actor_ref', $1, true)", actor_ref)
