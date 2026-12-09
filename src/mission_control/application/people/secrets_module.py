"""The Secrets module (10, 7.5): seals, stores, resolves and archives a tenant's secrets.

A value is sealed here, in the process that received it, before the store is called; no log
line, error or audit row holds it (R-10-33, R-10-35). A session activity resolves every secret it
uses once (R-10-43), and everything inside it reads those values through a `FixedResolver`.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from mission_control.application.ports.blob_custody_port import BlobScope as Scope
from mission_control.application.ports.secret_store_port import (
    CipherFailed,
    SecretCipher,
    SecretStorePort,
)
from mission_control.domain.json_value import JsonValue
from mission_control.domain.surface.edge_types import CallContext

UnavailableReason = Literal["unknown", "archived", "cipher"]


class SecretUnavailable(Exception):
    def __init__(self, name: str, reason: UnavailableReason) -> None:
        super().__init__(f"secret:{name} {reason}")
        self.name = name
        self.reason: UnavailableReason = reason


@dataclass(frozen=True)
class OpenSecret:  # a value with the hosts its owner lists for it now
    value: str
    hosts: tuple[str, ...]

    def __repr__(self) -> str:
        return f"OpenSecret(hosts={self.hosts!r})"


class SecretResolver(Protocol):  # what the model factory and the MCP client are given
    async def resolve(self, scope: Scope, names: Sequence[str]) -> Mapping[str, str]: ...


class SecretsModule:
    def __init__(self, store: SecretStorePort, cipher: SecretCipher) -> None:
        self.store = store
        self.cipher = cipher

    async def _open(self, scope: Scope, names: Sequence[str]) -> dict[str, OpenSecret | str]:
        """Each name to its open secret, or to the reason it is unavailable."""
        wanted = sorted(set(names))
        rows = await self.store.read(scope, wanted) if wanted else {}
        found: dict[str, OpenSecret | str] = {}
        for name in wanted:
            row = rows.get(name)
            if row is None:
                found[name] = "unknown"
            elif row.state != "active" or row.sealed is None or row.key_id is None:
                found[name] = "archived"
            else:
                try:
                    found[name] = OpenSecret(
                        self.cipher.open(scope, name, row.sealed, row.key_id), row.hosts
                    )
                except CipherFailed:
                    found[name] = "cipher"
        return found

    async def resolve(self, scope: Scope, names: Sequence[str]) -> Mapping[str, str]:
        values: dict[str, str] = {}
        for name, opened in (await self._open(scope, names)).items():
            if isinstance(opened, str):
                reason: UnavailableReason = (
                    "unknown" if opened == "unknown" else "archived" if opened == "archived"
                    else "cipher"
                )  # fmt: skip
                raise SecretUnavailable(name, reason)
            values[name] = opened.value
        return values

    async def resolve_present(self, scope: Scope, names: Sequence[str]) -> Mapping[str, OpenSecret]:
        return {
            name: opened
            for name, opened in (await self._open(scope, names)).items()
            if isinstance(opened, OpenSecret)
        }

    async def put(self, call: CallContext, name: str, value: str, hosts: Sequence[str]) -> bool:
        sealed, key_id = self.cipher.seal(Scope(call.tenant, call.application), name, value)
        return await self.store.put(call, name, sealed, key_id, hosts)

    async def archive(self, call: CallContext, name: str) -> None:
        await self.store.archive(call, name)

    async def world(self, scope: Scope) -> Mapping[str, JsonValue]:
        """The lookup's `secrets` and `ceiling`: names, states and hosts, never a value."""
        secrets: dict[str, JsonValue] = {}
        after = ""
        while True:
            page = await self.store.lines(scope, after, 100)
            for line in page:
                secrets[line.name] = {"state": line.state, "hosts": list(line.hosts)}
            if len(page) < 100:
                break
            after = page[-1].name
        ceiling = await self.store.ceiling(scope)
        return {"secrets": secrets, "ceiling": list(ceiling)}


class FixedResolver:  # a SecretResolver over values already resolved, in memory
    def __init__(self, values: Mapping[str, str]) -> None:
        self._values = dict(values)

    def __repr__(self) -> str:
        return f"FixedResolver(names={sorted(self._values)!r})"

    async def resolve(self, scope: Scope, names: Sequence[str]) -> Mapping[str, str]:
        found = {}
        for name in names:
            if name not in self._values:
                raise SecretUnavailable(name, "unknown")
            found[name] = self._values[name]
        return found
