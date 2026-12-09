"""The exit's proxy (10, 7.8): the mitmproxy addon around the pure decision of
`domain/sandbox/exit_rules.py`.

It serves the networked sandboxes of Mission Control's own sandbox provider and nothing else
(R-10-25). The seven steps of 7.8's table, by the hooks of the pinned library (mitmproxy 12.3.1,
read in D-READING):

1. Whose connection: the peer's address names the newest running sandbox row
   (`ExitStore.sandbox_at`); no row is 403 `no_sandbox` and no event; a store that cannot be read is
   503 `unavailable`.
2. What is asked: `CONNECT <host>:443` (`http_connect`), or plain HTTP for port 80
   (`requestheaders`); anything else is 403 `port`; a `Host` that names another host is 403
   `host_mismatch`.
3. Where it goes: `judge_name` first, so a refused name is never resolved; then the exit resolves (a
   fixture host to its address, asking no name server) and `judge_exit`. The judged address is the
   one connected to (`server_connect`).
4. No key: the TLS bytes are tunnelled unread (`tls_clienthello`, `ignore_connection`).
5. A key: the TLS is ended with a certificate of the exit's authority, the exit opens its own TLS
   checked against the public authorities, and each request gets `add_headers` (`request`).
6. A destination that fails: 502 (the library's own answer).
7. One event for each refusal of steps 2, 3 and 5 and each keyed request, written in batches at most
   `EXIT_BATCH_SECONDS` late.

No key is ever logged, put in an event or returned: an event holds the names of the keys added.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import socket
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from mitmproxy import connection, http, tcp, tls
from mitmproxy.proxy import server_hooks

from mission_control.application.ports.faults import StoreUnavailable
from mission_control.domain.sandbox.exit_rules import (
    ExitRules,
    add_headers,
    fixture_address,
    judge_exit,
    judge_name,
    needs_interception,
    normal_host,
)
from mission_control.domain.sandbox.sandbox_rules import (
    EXIT_BATCH_SECONDS,
    EXIT_CACHE_SECONDS,
    SecretGrant,
)

log = logging.getLogger(__name__)

MAX_HOST = 253
MAX_BATCH = 500


@dataclass(frozen=True)
class SandboxAtAddress:
    """What `read_sandbox_exit` returns for the sandbox at one address."""

    tenant: str
    application: str
    id: str
    hosts: tuple[str, ...]
    grants: tuple[SecretGrant, ...]


class ExitStore(Protocol):
    """The exit's calls on the login `mc_exit` (section 8)."""

    async def sandbox_at(self, address: str) -> SandboxAtAddress | None: ...

    async def ceiling(self, tenant: str, application: str) -> tuple[str, ...]: ...

    async def open_secrets(
        self, tenant: str, application: str, names: Sequence[str]
    ) -> Mapping[str, tuple[str, tuple[str, ...]]]: ...

    async def append_events(
        self, tenant: str, application: str, events: Sequence[Mapping[str, Any]]
    ) -> int: ...


type Resolve = Callable[[str], Awaitable[list[str]]]


async def resolve_host(host: str) -> list[str]:
    """The addresses a name server gives for `host`, port 443, TCP; [] when it gives none."""
    loop = asyncio.get_running_loop()
    try:
        found = await loop.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError:
        return []
    seen: list[str] = []
    for item in found:
        address = str(item[4][0])
        if address not in seen:
            seen.append(address)
    return seen


@dataclass(frozen=True)
class ExitSettings:
    own_hosts: tuple[str, ...]
    fixtures: tuple[tuple[str, str], ...] = ()
    cache_seconds: int = EXIT_CACHE_SECONDS
    batch_seconds: float = EXIT_BATCH_SECONDS


@dataclass
class _Held[T]:
    value: T
    at: float


@dataclass
class _Connection:
    """What the exit knows of one sandbox connection; nothing outlives the connection."""

    peer: str
    sandbox: SandboxAtAddress | None = None
    read_at: float = 0.0
    host: str | None = None  # the host of the CONNECT
    addresses: tuple[str, ...] = ()
    add: tuple[SecretGrant, ...] = ()
    intercept: bool = False
    judged: dict[str, tuple[str, ...]] = field(default_factory=dict)
    tunnels: list[tcp.TCPFlow] = field(default_factory=list)


class ExitAddon:
    """The addon the exit process adds to a mitmproxy master."""

    def __init__(
        self,
        store: ExitStore,
        settings: ExitSettings,
        resolve: Resolve = resolve_host,
        new_id: Callable[[], uuid.UUID] = uuid.uuid4,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.store = store
        self.settings = settings
        self.resolve = resolve
        self.new_id = new_id
        self.clock = clock
        self.connections: dict[str, _Connection] = {}
        self.ceilings: dict[str, _Held[tuple[str, ...]]] = {}
        self.opened: dict[
            tuple[str, tuple[str, ...]], _Held[Mapping[str, tuple[str, tuple[str, ...]]]]
        ] = {}
        self.own_addresses: _Held[tuple[str, ...]] = _Held((), float("-inf"))
        self.pending: list[tuple[str, str, dict[str, Any]]] = []
        self.flusher: asyncio.Task[None] | None = None
        self.rejudger: asyncio.Task[None] | None = None

    # ------------------------------------------------------------------ the lifecycle hooks

    def running(self) -> None:
        self.flusher = asyncio.create_task(self._flush_forever())
        self.rejudger = asyncio.create_task(self._rejudge_forever())

    async def done(self) -> None:
        for task in (self.flusher, self.rejudger):
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        await self.flush()

    def client_connected(self, client: connection.Client) -> None:
        self.connections[client.id] = _Connection(peer=str(client.peername[0]))

    def client_disconnected(self, client: connection.Client) -> None:
        self.connections.pop(client.id, None)

    # --------------------------------------------------------------------------- the reads

    async def _sandbox(self, conn: _Connection) -> SandboxAtAddress | None:
        """Step 1: the row at the peer's address, read again once each hold period."""
        now = self.clock()
        if conn.read_at == 0.0 or now - conn.read_at > self.settings.cache_seconds:
            conn.sandbox = await self.store.sandbox_at(_strip_mapped(conn.peer))
            conn.read_at = now
        return conn.sandbox

    async def _ceiling(self, sandbox: SandboxAtAddress) -> tuple[str, ...]:
        held = self.ceilings.get(sandbox.tenant)
        now = self.clock()
        if held is None or now - held.at > self.settings.cache_seconds:
            held = _Held(await self.store.ceiling(sandbox.tenant, sandbox.application), now)
            self.ceilings[sandbox.tenant] = held
        return held.value

    async def _own_addresses(self) -> tuple[str, ...]:
        """Rule 3: what the exact names of `MC_OWN_HOSTS` resolve to, held as the rules are."""
        now = self.clock()
        if now - self.own_addresses.at > self.settings.cache_seconds:
            found: list[str] = []
            for name in self.settings.own_hosts:
                if "*" not in name:
                    found += await self.resolve(name)
            self.own_addresses = _Held(tuple(found), now)
        return self.own_addresses.value

    async def _rules(self, sandbox: SandboxAtAddress) -> ExitRules:
        return ExitRules(
            sandbox=sandbox.id,
            hosts=sandbox.hosts,
            secrets=sandbox.grants,
            own_hosts=self.settings.own_hosts,
            ceiling=await self._ceiling(sandbox),
            own_addresses=await self._own_addresses(),
            fixtures=self.settings.fixtures,
        )

    async def _open(
        self, sandbox: SandboxAtAddress, grants: Sequence[SecretGrant]
    ) -> Mapping[str, tuple[str, tuple[str, ...]]]:
        names = tuple(sorted({g.name for g in grants}))
        key = (sandbox.tenant, names)
        held = self.opened.get(key)
        now = self.clock()
        if held is None or now - held.at > self.settings.cache_seconds:
            held = _Held(
                await self.store.open_secrets(sandbox.tenant, sandbox.application, names), now
            )
            self.opened[key] = held
        return held.value

    # --------------------------------------------------------------------------- the judging

    async def _addresses(self, rules: ExitRules, host: str) -> list[str]:
        fixture = fixture_address(rules, host)
        return [fixture] if fixture is not None else await self.resolve(normal_host(host))

    async def _judge(
        self, flow: http.HTTPFlow, conn: _Connection, host: str, tls_on: bool
    ) -> tuple[SandboxAtAddress, ExitRules, tuple[str, ...], tuple[SecretGrant, ...]] | None:
        """Steps 1 and 3 for one destination; None once `flow` holds the refusal."""
        sandbox = await self._read_or_refuse(flow, conn)
        if sandbox is None:
            return None
        rules = await self._rules(sandbox)
        refusal = judge_name(rules, host)
        if refusal is not None:
            self._refuse(flow, sandbox, host, refusal)
            return None
        addresses = await self._addresses(rules, host)
        decision = judge_exit(rules, host, addresses, tls_on)
        if not decision.allow:
            self._refuse(flow, sandbox, host, decision.refusal or "no_address")
            return None
        return sandbox, rules, tuple(addresses), decision.add

    async def _read_or_refuse(
        self, flow: http.HTTPFlow, conn: _Connection
    ) -> SandboxAtAddress | None:
        try:
            sandbox = await self._sandbox(conn)
        except StoreUnavailable:
            flow.response = _answer(503, "unavailable")
            return None
        if sandbox is None:
            flow.response = _answer(403, "no_sandbox")
        return sandbox

    def _refuse(
        self, flow: http.HTTPFlow, sandbox: SandboxAtAddress, host: str, outcome: str
    ) -> None:
        flow.response = _answer(403, outcome)
        self._event(sandbox, host, outcome, ())

    def _event(
        self, sandbox: SandboxAtAddress, host: str, outcome: str, secrets: Sequence[str]
    ) -> None:
        fixture = any(name == normal_host(host) for name, _ in self.settings.fixtures)
        self.pending.append(
            (
                sandbox.tenant,
                sandbox.application,
                {
                    "id": str(self.new_id()),
                    "sandbox_id": sandbox.id,
                    "at": datetime.now(UTC).isoformat(),
                    "host": normal_host(host)[:MAX_HOST],
                    "outcome": outcome,
                    "secrets": list(secrets),
                    "fixture": fixture,
                },
            )
        )

    # ------------------------------------------------------------------------ the HTTP hooks

    async def http_connect(self, flow: http.HTTPFlow) -> None:
        """Step 2 for TLS: `CONNECT <host>:443` and nothing else, then step 3."""
        conn = self._conn(flow.client_conn)
        host = flow.request.host
        if flow.request.port != 443:
            sandbox = await self._read_or_refuse(flow, conn)
            if sandbox is not None:
                self._refuse(flow, sandbox, host, "port")
            return
        judged = await self._judge(flow, conn, host, tls_on=True)
        if judged is None:
            return
        _, rules, addresses, add = judged
        conn.host = normal_host(host)
        conn.addresses = addresses
        conn.add = add
        conn.intercept = needs_interception(rules, host)
        conn.judged[conn.host] = addresses

    def tls_clienthello(self, data: tls.ClientHelloData) -> None:
        """Step 4: a host that receives no key is tunnelled unread; step 5 otherwise."""
        conn = self.connections.get(data.context.client.id)
        if conn is None or conn.host is None:
            return
        if conn.intercept:
            return
        sni = data.client_hello.sni
        if sni is None or normal_host(sni) != conn.host:
            # Another server name is not tunnelled: the TLS is ended here, and each request of it is
            # refused `host_mismatch` with no key (7.8 steps 4 and 5).
            conn.intercept = True
            return
        data.ignore_connection = True

    def tcp_start(self, flow: tcp.TCPFlow) -> None:
        conn = self.connections.get(flow.client_conn.id)
        if conn is not None:
            conn.tunnels.append(flow)

    def server_connect(self, data: server_hooks.ServerConnectionHookData) -> None:
        """Connect to a judged address and to no other (R-10-27)."""
        conn = self.connections.get(data.client.id)
        if conn is None or data.server.address is None:
            data.server.error = "not judged"
            return
        host, port = str(data.server.address[0]), int(data.server.address[1])
        addresses = conn.judged.get(normal_host(host))
        if not addresses:
            data.server.error = "not judged"
            return
        if data.server.sni is None and port == 443:
            data.server.sni = normal_host(host)
        data.server.address = (addresses[0], port)

    async def requestheaders(self, flow: http.HTTPFlow) -> None:
        """Plain HTTP (steps 2 and 3, no key), or a request inside an intercepted tunnel (5)."""
        if flow.response is not None or flow.request.method == "CONNECT":
            return
        conn = self._conn(flow.client_conn)
        if conn.host is not None:
            await self._inside_tunnel(flow, conn)
            return
        await self._plain(flow, conn)

    async def _plain(self, flow: http.HTTPFlow, conn: _Connection) -> None:
        host = flow.request.host
        if flow.request.scheme != "http" or flow.request.port != 80:
            sandbox = await self._read_or_refuse(flow, conn)
            if sandbox is not None:
                self._refuse(flow, sandbox, host, "port")
            return
        header = flow.request.host_header
        if header is not None and _host_of(header) != normal_host(host):
            sandbox = await self._read_or_refuse(flow, conn)
            if sandbox is not None:
                self._refuse(flow, sandbox, host, "host_mismatch")
            return
        judged = await self._judge(flow, conn, host, tls_on=False)
        if judged is not None:
            conn.judged[normal_host(host)] = judged[2]

    async def _inside_tunnel(self, flow: http.HTTPFlow, conn: _Connection) -> None:
        assert conn.host is not None
        if _host_of(flow.request.host_header or flow.request.host) != conn.host:
            sandbox = await self._read_or_refuse(flow, conn)
            if sandbox is not None:
                self._refuse(flow, sandbox, conn.host, "host_mismatch")
            return
        # Rule 9: once each hold period, the name is judged again with the rules read anew.
        sandbox = await self._read_or_refuse(flow, conn)
        if sandbox is None:
            return
        rules = await self._rules(sandbox)
        refusal = judge_name(rules, conn.host)
        if refusal is not None:
            self._refuse(flow, sandbox, conn.host, refusal)
            return
        grants = tuple(g for g in sandbox.grants if g in conn.add)
        if not grants:
            return
        try:
            opened = await self._open(sandbox, grants)
        except StoreUnavailable:
            flow.response = _answer(503, "unavailable")
            return
        headers = add_headers(grants, conn.host, opened)
        for name, value in headers:
            flow.request.headers[name] = value
        if headers:
            added = [g.name for g in grants if g.name in opened]
            self._event(sandbox, conn.host, "keyed", added)

    # ------------------------------------------------------------------------ the background

    def _conn(self, client: connection.Client) -> _Connection:
        conn = self.connections.get(client.id)
        if conn is None:
            conn = self.connections[client.id] = _Connection(peer=str(client.peername[0]))
        return conn

    async def flush(self) -> None:
        """Step 7: one call for each tenant of a batch; a batch that fails is sent again."""
        if not self.pending:
            return
        batch, self.pending = self.pending, []
        by_tenant: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for tenant, application, event in batch:
            by_tenant.setdefault((tenant, application), []).append(event)
        for (tenant, application), events in by_tenant.items():
            for start in range(0, len(events), MAX_BATCH):
                part = events[start : start + MAX_BATCH]
                try:
                    await self.store.append_events(tenant, application, part)
                except Exception as error:  # the database: kept and sent again, each id writes once
                    log.warning("exit events not written yet: %s", type(error).__name__)
                    self.pending.extend((tenant, application, e) for e in part)

    async def _flush_forever(self) -> None:
        while True:
            await asyncio.sleep(self.settings.batch_seconds)
            await self.flush()

    async def _rejudge_forever(self) -> None:
        """Rule 9 for a kept tunnel: judged again once each period, closed when now refused."""
        while True:
            await asyncio.sleep(max(self.settings.cache_seconds, 1))
            for conn in list(self.connections.values()):
                live = [f for f in conn.tunnels if f.live]
                conn.tunnels = live
                if not live or conn.host is None:
                    continue
                with contextlib.suppress(StoreUnavailable):
                    conn.read_at = 0.0
                    sandbox = await self._sandbox(conn)
                    refused = sandbox is None or judge_name(await self._rules(sandbox), conn.host)
                    if refused:
                        for flow in live:
                            flow.kill()  # type: ignore[no-untyped-call]


async def serve_exit(
    addon: ExitAddon, bind: tuple[str, int], confdir: str, upstream_authorities: str
) -> None:
    """Run the proxy until it stops: regular proxy mode on `bind`, the authority of `confdir`,
    upstream certificates checked against `upstream_authorities` (a PEM bundle), HTTP/3 and the
    onboarding page off. Only the addons the seven steps need are loaded."""
    from mitmproxy import options
    from mitmproxy.addons import core, disable_h2c, next_layer, proxyserver, tlsconfig
    from mitmproxy.master import Master

    opts = options.Options(
        listen_host=bind[0],
        listen_port=bind[1],
        mode=["regular"],
        confdir=confdir,
        ssl_verify_upstream_trusted_ca=upstream_authorities,
        ssl_insecure=False,
        http3=False,
    )
    master = Master(opts)
    master.addons.add(  # type: ignore[no-untyped-call]
        core.Core(),
        disable_h2c.DisableH2C(),
        proxyserver.Proxyserver(),  # type: ignore[no-untyped-call]
        next_layer.NextLayer(),
        tlsconfig.TlsConfig(),
        addon,
    )
    await master.run()


def _host_of(header: str) -> str:
    """The host of a `Host` header or `:authority`, its port removed."""
    if header.startswith("[") and "]" in header:
        return normal_host(header[1 : header.index("]")])
    name, colon, port = header.rpartition(":")
    if colon and port.isdigit() and ":" not in name:
        header = name
    return normal_host(header)


def _strip_mapped(address: str) -> str:
    return address.removeprefix("::ffff:")


def _answer(status: int, word: str) -> http.Response:
    """A refusal whose reason phrase and body are its word, so a status line alone shows it."""
    response = http.Response.make(status, word.encode(), {"Content-Type": "text/plain"})
    response.reason = word
    return response
