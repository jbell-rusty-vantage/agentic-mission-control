"""Tenant-scoped storage for catalog versions and their audit records (08, 7.3)."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from mission_control.domain.catalog.catalog_items import (
    ItemFile,
    ItemRefused,
    ToolDefinition,
    parse_ref,
    version_key,
)
from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.engine.compiler.manifest_types import Ref
from mission_control.domain.surface.edge_types import (
    Actor,
    CallContext,
    JsonValue,
    PrincipalId,
    TenantId,
)


@dataclass(frozen=True)
class StoredItem:
    ref: Ref
    hash: Hash
    state: Literal["active", "retired", "revoked"]
    admitted: bool
    runnable: bool
    granted: bool
    document: bytes
    tool_definitions: tuple[ToolDefinition, ...] | None
    definitions_hash: Hash | None
    footprint: Mapping[str, JsonValue] | None
    publisher: PrincipalId | None


@dataclass(frozen=True)
class CatalogRead:
    generation: str
    resolved: Mapping[str, Ref | None]
    items: Mapping[Ref, StoredItem]


@dataclass(frozen=True)
class PutResult:
    ref: Ref
    hash: Hash
    generation: str
    created: bool


@dataclass(frozen=True)
class StateResult:
    ref: Ref
    state: Literal["retired", "revoked"]
    generation: str
    changed: bool


@dataclass(frozen=True)
class DefinitionsResult:
    ref: Ref
    definitions_hash: Hash
    generation: str
    changed: bool


@dataclass(frozen=True)
class ItemRow:
    ref: Ref
    version_key: str
    state: Literal["active", "retired", "revoked"]
    admitted: bool
    runnable: bool
    newest: bool
    publisher: PrincipalId | None


@dataclass(frozen=True)
class ActBy:
    subject: PrincipalId
    actor_chain: tuple[Actor, ...]
    authority: Mapping[str, JsonValue]
    request_id: str

    @classmethod
    def from_call(cls, call: CallContext) -> "ActBy":
        """Keep the verified identity and original authority for the audit row."""
        return cls(call.subject, call.actor_chain, call.authority, call.request_id)


@dataclass(frozen=True)
class ListCursor:
    kind: str
    item: str
    version_key: str

    @classmethod
    def after(cls, ref: str) -> "ListCursor":
        """Resume after an exact version or refuse an invalid cursor."""
        parts = parse_ref(ref)
        if parts is None or parts.moving:
            raise ItemRefused("ITEM_INVALID", "after")
        return cls(parts.kind, parts.item, version_key(parts.version))


class CatalogRefused(Exception):
    def __init__(self, code: str, reason: str | None, detail: Mapping[str, JsonValue]) -> None:
        super().__init__(code)
        self.code = code
        self.reason = reason
        self.detail = detail


class CatalogPort(Protocol):
    async def navigate(
        self,
        tenant: TenantId,
        viewer: PrincipalId,
        mode: Literal["orient", "find", "describe"],
        request: Mapping[str, object],
    ) -> Mapping[str, object]: ...
    async def index_search(
        self,
        tenant: TenantId,
        viewer: PrincipalId,
        ref: Ref,
        digest: Hash,
        definitions_hash: str | None,
        docs: Sequence[Mapping[str, object]],
    ) -> bool: ...

    async def granted(
        self, tenant: TenantId, viewer: PrincipalId, kind: str, item: str
    ) -> bool: ...

    async def read(
        self, tenant: TenantId, viewer: PrincipalId, refs: Sequence[str]
    ) -> CatalogRead: ...
    async def put(
        self,
        tenant: TenantId,
        item: ItemFile,
        admitted: bool,
        by: ActBy | None,
        replace: bool = False,
    ) -> PutResult: ...

    async def set_state(
        self, tenant: TenantId, ref: Ref, state: Literal["retired", "revoked"], by: ActBy
    ) -> StateResult: ...
    async def approve_definitions(
        self,
        tenant: TenantId,
        ref: Ref,
        definitions: Sequence[ToolDefinition],
        definitions_hash: Hash,
        by: ActBy,
    ) -> DefinitionsResult: ...
    async def list_rows(
        self,
        tenant: TenantId,
        kind: str | None,
        state: str | None,
        after: ListCursor | None,
        limit: int,
        viewer: PrincipalId,
    ) -> Sequence[ItemRow]: ...
