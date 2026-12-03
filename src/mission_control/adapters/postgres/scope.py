"""The tenant scope of a database call (01, 7.7 and A7).

The convention every generated wrapper keeps: a transaction is bound to one tenant by
`set_config('mc.tenant_id', <tenant>, true)`, for the transaction only, and by nothing else
(R-01-25, R-01-26). Of 01's code, only this file names that setting (7.7 rule 4); today's helpers
in `run_control/canonical.py` still set it for the files of the waiting list that call them, and
go with them. A generated wrapper calls exactly one of `call_function`, `run_read` and
`call_installation_function`; a handler passes `scope_of(call)`.

The statements here are the only SQL text of 01's code outside the generated wrappers; today's
adapters on the waiting list still hold their own until their owners refactor them. A function's
name is a constant the wrapper passes, held to `^[a-z][a-z0-9_]{0,62}$`, and each
argument is one numbered parameter: no value is ever part of the text.

`AsyncpgLoginPool` is the pool of one login a process holds (`PROCESS_LOGINS`, 7.8). It connects
lazily, so building it opens nothing, and it turns a database that cannot be reached into
`StoreUnavailable("database")` (A7, the table of faults).
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

import asyncpg
import asyncpg.exceptions as pg_errors

from mission_control.application.ports.faults import StoreUnavailable

if TYPE_CHECKING:  # 7.7: at run time this file imports the driver and the two faults alone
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
)
REPEATABLE: tuple[type[BaseException], ...] = (
    pg_errors.SerializationError,
    pg_errors.DeadlockDetectedError,
)


# What a function call raises when the database refuses it, for a caller outside this folder: only
# `adapters/postgres/` imports the driver (02, 7.1 rule 5).
DATABASE_REFUSALS: tuple[type[BaseException], ...] = (asyncpg.PostgresError,)


def read_sqlstate(error: BaseException) -> str | None:
    """The SQLSTATE a database refusal carries, or None for any other error."""
    return str(error.sqlstate) if isinstance(error, asyncpg.PostgresError) else None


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


class _TransactionLogin:
    def __init__(self, login: str, connection: asyncpg.Connection) -> None:
        self.login = login
        self.connection = connection

    @asynccontextmanager
    async def acquire(self) -> AsyncIterator[asyncpg.Connection]:
        yield self.connection


async def in_transaction[T](pool: LoginPool, work: Callable[[LoginPool], Awaitable[T]]) -> T:
    """Run generated wrappers under one commit, retaining their row locks across calls."""

    async def apply(connection: asyncpg.Connection) -> T:
        return await work(_TransactionLogin(pool.login, connection))

    return await _transact(pool, apply, readonly=False)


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
