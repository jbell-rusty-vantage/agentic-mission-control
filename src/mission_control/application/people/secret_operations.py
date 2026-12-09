"""The five operations of the Secrets module (10, 7.5 and 12.2): their entries, types and handlers.

`put_secret` is offered on the API and the command line and never on the MCP server, so a value is
never typed into a window a model reads (SD-4). Its `value` is a secret field: `missionctl` reads it
from standard input or a file and never echoes it. No reply, refusal or log line holds a value.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from mission_control.application.edge.edge_codes import edge_refusal, fingerprint
from mission_control.application.people.secrets_module import SecretsModule
from mission_control.application.ports.blob_custody_port import BlobScope as Scope
from mission_control.application.ports.secret_store_port import SecretRefused
from mission_control.domain.engine.compiler.findings import Refusal, Remedy
from mission_control.domain.engine.compiler.manifest_types import JsonPointer
from mission_control.domain.sandbox.sandbox_checks import SANDBOX_CODES
from mission_control.domain.sandbox.sandbox_rules import (
    EVERY_HOST,
    LOCALHOST,
    MAX_CEILING_HOSTS,
    MAX_SECRET_HOSTS,
    is_host_pattern,
    is_secret_name,
)
from mission_control.domain.surface.edge_types import (
    CallContext,
    Handler,
    OperationEntry,
    PrincipalKind,
    SecretText,
    Surface,
)

OWNER = "Secrets module"
FEATURES = ("mc.sandbox-environment", "mc.sandbox-lab")
ALL: frozenset[Surface] = frozenset({"api", "mcp", "cli"})
NO_MCP: frozenset[Surface] = frozenset({"api", "cli"})
MIN_VALUE, MAX_VALUE = 8, 8192
_CODES = {entry.code: entry for entry in SANDBOX_CODES}
SECRET_OPERATIONS = (
    "put_secret",
    "archive_secret",
    "list_secrets",
    "set_host_ceiling",
    "show_host_ceiling",
)


@dataclass(frozen=True)
class PutSecretRequest:
    name: str
    value: SecretText
    hosts: tuple[str, ...]


@dataclass(frozen=True)
class PutSecretReply:
    name: str
    created: bool
    hosts: tuple[str, ...]


@dataclass(frozen=True)
class SecretNameRequest:
    name: str


@dataclass(frozen=True)
class ArchiveSecretReply:
    name: str
    state: str


@dataclass(frozen=True)
class ListSecretsRequest:
    after: str | None = None
    limit: int = 50


@dataclass(frozen=True)
class SecretListLine:
    name: str
    state: str
    hosts: tuple[str, ...]
    changed_at: datetime


@dataclass(frozen=True)
class ListSecretsReply:
    secrets: tuple[SecretListLine, ...]
    next: str | None


@dataclass(frozen=True)
class SetHostCeilingRequest:
    hosts: tuple[str, ...]


@dataclass(frozen=True)
class ShowHostCeilingRequest:
    pass


@dataclass(frozen=True)
class HostCeilingReply:
    hosts: tuple[str, ...]


def secret_refusal(code: str, reason: str | None, where: str = "", **fields: str) -> Refusal:
    entry = _CODES[code]
    assert entry.kind is not None and entry.retry_safe is not None
    what = {
        "SECRET_INVALID": f"The secret is not valid: {reason}.",
        "SECRET_NOT_FOUND": f"No secret is named {fields.get('name', '')!r}.",
        "HOST_CEILING_INVALID": f"The host ceiling is not valid: {reason}.",
    }.get(code, entry.meaning)
    return Refusal(
        code,
        reason if entry.reasons else None,
        JsonPointer(where),
        what,
        entry.meaning,
        entry.retry_safe,
        Remedy(entry.what_to_change),
        f"refusal:{code}",
        entry.kind,
        fingerprint(code, reason if entry.reasons else None, where, None),
    )


def _scope(call: CallContext) -> Scope:
    return Scope(call.tenant, call.application)


def _hosts_valid(hosts: object, production: bool) -> bool:
    if not isinstance(hosts, (list, tuple)) or not 1 <= len(hosts) <= MAX_SECRET_HOSTS:
        return False
    return all(is_host_pattern(h) or (h == LOCALHOST and not production) for h in hosts)


def secret_operations(secrets: SecretsModule, production: bool) -> tuple[OperationEntry, ...]:
    async def put(call: CallContext, request: PutSecretRequest) -> PutSecretReply | Refusal:
        if not is_secret_name(request.name):
            return secret_refusal("SECRET_INVALID", "name", "/name")
        value = request.value
        if (
            not isinstance(value, str)
            or not MIN_VALUE <= len(value) <= MAX_VALUE
            or "\n" in value
            or "\r" in value
        ):
            return secret_refusal("SECRET_INVALID", "value", "/value")
        if not _hosts_valid(request.hosts, production):
            return secret_refusal("SECRET_INVALID", "hosts", "/hosts")
        try:
            created = await secrets.put(call, request.name, value, list(request.hosts))
        except SecretRefused as error:
            return secret_refusal(error.code, error.reason, name=request.name)
        return PutSecretReply(request.name, created, tuple(request.hosts))

    async def archive(
        call: CallContext, request: SecretNameRequest
    ) -> ArchiveSecretReply | Refusal:
        if not is_secret_name(request.name):
            return secret_refusal("SECRET_INVALID", "name", "/name")
        try:
            await secrets.archive(call, request.name)
        except SecretRefused as error:
            return secret_refusal(error.code, error.reason, "/name", name=request.name)
        return ArchiveSecretReply(request.name, "archived")

    async def list_secrets(
        call: CallContext, request: ListSecretsRequest
    ) -> ListSecretsReply | Refusal:
        if not isinstance(request.limit, int) or not 1 <= request.limit <= 100:
            return secret_refusal("SECRET_INVALID", "limit", "/limit")
        after = request.after or ""
        if after and not is_secret_name(after):
            return secret_refusal("SECRET_INVALID", "name", "/after")
        lines = await secrets.store.lines(_scope(call), after, request.limit + 1)
        page = lines[: request.limit]
        return ListSecretsReply(
            tuple(SecretListLine(s.name, s.state, s.hosts, s.changed_at) for s in page),
            page[-1].name if len(lines) > request.limit and page else None,
        )

    async def set_ceiling(
        call: CallContext, request: SetHostCeilingRequest
    ) -> HostCeilingReply | Refusal:
        hosts = list(request.hosts)
        if len(hosts) > MAX_CEILING_HOSTS:
            return secret_refusal("HOST_CEILING_INVALID", "too_many", "/hosts")
        if hosts != [EVERY_HOST] and not all(is_host_pattern(h) for h in hosts):
            return secret_refusal("HOST_CEILING_INVALID", "pattern", "/hosts")
        try:
            await secrets.store.set_ceiling(call, hosts)
        except SecretRefused as error:
            return secret_refusal(error.code, error.reason, "/hosts")
        return HostCeilingReply(tuple(hosts))

    async def show_ceiling(call: CallContext, request: ShowHostCeilingRequest) -> HostCeilingReply:
        return HostCeilingReply(await secrets.store.ceiling(_scope(call)))

    return secret_entries(
        {
            "put_secret": owner_only(put),
            "archive_secret": owner_only(archive),
            "list_secrets": list_secrets,
            "set_host_ceiling": owner_only(set_ceiling),
            "show_host_ceiling": show_ceiling,
        }
    )


def owner_only(handler: Handler) -> Handler:
    """The tenant's owner alone stores, archives and sets the ceiling (O-10-2): 01's
    `OwnerAuthority` gives the owner the grant `owner`; a scoped person holds another."""

    async def handle(call: CallContext, request: object) -> object:
        if call.authority.get("grant") != "owner":
            return edge_refusal("PERSON_ONLY", call.request_id and "the tenant's owner")
        return await handler(call, request)

    return handle


def secret_entries(handlers: dict[str, Handler]) -> tuple[OperationEntry, ...]:
    person: frozenset[PrincipalKind] = frozenset({"person"})
    both: frozenset[PrincipalKind] = frozenset({"person", "agent"})
    return (
        OperationEntry(
            "put_secret", "act", person, True, FEATURES, OWNER, PutSecretRequest, PutSecretReply,
            "Store a secret of the tenant by name, with the hosts it may be sent to. The value is "
            "sealed and never returned.", None, NO_MCP, None, handlers["put_secret"],
        ),
        OperationEntry(
            "archive_secret", "act", person, True, FEATURES, OWNER, SecretNameRequest,
            ArchiveSecretReply, "Archive a secret: its value is purged and its name kept. It stops "
            "working at the next boundary.", "people", ALL, None, handlers["archive_secret"],
        ),
        OperationEntry(
            "list_secrets", "read", both, False, FEATURES, OWNER, ListSecretsRequest,
            ListSecretsReply, "List the tenant's secrets by name, a page at a time, with their "
            "states and hosts. No value is ever shown.", "people", ALL, None,
            handlers["list_secrets"],
        ),
        OperationEntry(
            "set_host_ceiling", "act", person, True, FEATURES, OWNER, SetHostCeilingRequest,
            HostCeilingReply, "Set the tenant's host ceiling: the hosts no grant may pass, or `*` "
            "for every public host.", "people", ALL, None, handlers["set_host_ceiling"],
        ),
        OperationEntry(
            "show_host_ceiling", "read", both, False, FEATURES, OWNER, ShowHostCeilingRequest,
            HostCeilingReply, "Show the tenant's host ceiling.", "people", ALL, None,
            handlers["show_host_ceiling"],
        ),
    )  # fmt: skip
