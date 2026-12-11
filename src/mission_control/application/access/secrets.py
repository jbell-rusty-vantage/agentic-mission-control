"""Store, archive and list tenant secrets, and read or set their host ceiling.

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
from mission_control.application.ports.secret_store_port import SecretRefused, SecretStorePort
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
from mission_control.domain.surface.edge_types import CallContext, SecretText

# Secret values are sealed as a single line within the store's documented size range.
MIN_VALUE, MAX_VALUE = 8, 8192
# Fetch at most one extra row to determine whether a page has a successor.
MAX_PAGE = 100
_CODES = {entry.code: entry for entry in SANDBOX_CODES}


@dataclass(frozen=True)
class PutSecretRequest:
    """A secret name, value and the hosts allowed to receive it."""

    name: str
    value: SecretText
    hosts: tuple[str, ...]


@dataclass(frozen=True)
class PutSecretReply:
    """The stored name and hosts, and whether the name was created."""

    name: str
    created: bool
    hosts: tuple[str, ...]


@dataclass(frozen=True)
class SecretNameRequest:
    """The name of a secret to archive."""

    name: str


@dataclass(frozen=True)
class ArchiveSecretReply:
    """The name and state of the archived secret."""

    name: str
    state: str


@dataclass(frozen=True)
class ListSecretsRequest:
    """The page cursor and maximum number of secret names."""

    after: str | None = None
    limit: int = 50


@dataclass(frozen=True)
class SecretListLine:
    """The public metadata of one secret."""

    name: str
    state: str
    hosts: tuple[str, ...]
    changed_at: datetime


@dataclass(frozen=True)
class ListSecretsReply:
    """A page of secret metadata and the next cursor."""

    secrets: tuple[SecretListLine, ...]
    next: str | None


@dataclass(frozen=True)
class SetHostCeilingRequest:
    """The hosts the tenant allows at most."""

    hosts: tuple[str, ...]


@dataclass(frozen=True)
class ShowHostCeilingRequest:
    """Read the tenant host ceiling without filters."""


@dataclass(frozen=True)
class HostCeilingReply:
    """The allowed hosts in the tenant ceiling."""

    hosts: tuple[str, ...]


def secret_refusal(code: str, reason: str | None, where: str = "", **fields: str) -> Refusal:
    """Describe a rejected secret or host ceiling without exposing any value."""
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


class TenantSecrets:
    """Manage tenant secrets and the maximum host grant.

    Used by: AccessHandlers. Calls: SecretsModule and SecretStorePort.
    Spec: 10, 7.5 and 12.2.
    """

    def __init__(self, secrets: SecretsModule, store: SecretStorePort, production: bool) -> None:
        self.secrets = secrets
        self.store = store
        self.production = production

    def _check_owner(self, call: CallContext) -> Refusal | None:
        # Preserve the published refusal path until the dispatcher checks owner authority.
        if not call.authority_reader.is_owner:
            return edge_refusal("PERSON_ONLY", call.request_id and "the tenant's owner")
        return None

    async def put(self, call: CallContext, request: PutSecretRequest) -> PutSecretReply | Refusal:
        """Store or replace a secret after checking the caller and its input."""
        owner_refusal = self._check_owner(call)
        if owner_refusal is not None:
            return owner_refusal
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
        if not _hosts_valid(request.hosts, self.production):
            return secret_refusal("SECRET_INVALID", "hosts", "/hosts")
        try:
            created = await self.secrets.put(call, request.name, value, list(request.hosts))
        except SecretRefused as error:
            return secret_refusal(error.code, error.reason, name=request.name)
        return PutSecretReply(request.name, created, tuple(request.hosts))

    async def archive(
        self, call: CallContext, request: SecretNameRequest
    ) -> ArchiveSecretReply | Refusal:
        """Purge the named secret value while retaining its name."""
        owner_refusal = self._check_owner(call)
        if owner_refusal is not None:
            return owner_refusal
        if not is_secret_name(request.name):
            return secret_refusal("SECRET_INVALID", "name", "/name")
        try:
            await self.secrets.archive(call, request.name)
        except SecretRefused as error:
            return secret_refusal(error.code, error.reason, "/name", name=request.name)
        return ArchiveSecretReply(request.name, "archived")

    async def list_page(
        self, call: CallContext, request: ListSecretsRequest
    ) -> ListSecretsReply | Refusal:
        """List a bounded page of metadata for this tenant."""
        if not isinstance(request.limit, int) or not 1 <= request.limit <= MAX_PAGE:
            return secret_refusal("SECRET_INVALID", "limit", "/limit")
        after = request.after or ""
        if after and not is_secret_name(after):
            return secret_refusal("SECRET_INVALID", "name", "/after")
        lines = await self.store.lines(_scope(call), after, request.limit + 1)
        page = lines[: request.limit]
        return ListSecretsReply(
            tuple(
                SecretListLine(line.name, line.state, line.hosts, line.changed_at) for line in page
            ),
            page[-1].name if len(lines) > request.limit and page else None,
        )

    async def set_ceiling(
        self, call: CallContext, request: SetHostCeilingRequest
    ) -> HostCeilingReply | Refusal:
        """Set the maximum host grant for this tenant."""
        owner_refusal = self._check_owner(call)
        if owner_refusal is not None:
            return owner_refusal
        hosts = list(request.hosts)
        if len(hosts) > MAX_CEILING_HOSTS:
            return secret_refusal("HOST_CEILING_INVALID", "too_many", "/hosts")
        if hosts != [EVERY_HOST] and not all(is_host_pattern(h) for h in hosts):
            return secret_refusal("HOST_CEILING_INVALID", "pattern", "/hosts")
        try:
            await self.store.set_ceiling(call, hosts)
        except SecretRefused as error:
            return secret_refusal(error.code, error.reason, "/hosts")
        return HostCeilingReply(tuple(hosts))

    async def show_ceiling(
        self, call: CallContext, request: ShowHostCeilingRequest
    ) -> HostCeilingReply:
        """Read the tenant ceiling without opening any secret."""
        return HostCeilingReply(await self.store.ceiling(_scope(call)))
