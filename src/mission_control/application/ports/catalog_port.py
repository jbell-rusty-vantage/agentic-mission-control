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
    """Immutable catalog version, stored document and tool pin."""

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
    """One generation of resolved references and visible item versions."""

    generation: str
    resolved: Mapping[str, Ref | None]
    items: Mapping[Ref, StoredItem]


@dataclass(frozen=True)
class PutResult:
    """Version, content hash and generation after a put."""

    ref: Ref
    hash: Hash
    generation: str
    created: bool


@dataclass(frozen=True)
class StateResult:
    """Version state and whether the transition changed it."""

    ref: Ref
    state: Literal["retired", "revoked"]
    generation: str
    changed: bool


@dataclass(frozen=True)
class AdmitResult:
    """The admitted version and whether this act admitted it."""

    ref: Ref
    admitted: bool
    generation: str
    changed: bool


@dataclass(frozen=True)
class DefinitionsResult:
    """Approved tool pin and whether the approval changed it."""

    ref: Ref
    definitions_hash: Hash
    generation: str
    changed: bool


@dataclass(frozen=True)
class ItemRow:
    """Version summary used in a filtered catalog listing."""

    ref: Ref
    version_key: str
    state: Literal["active", "retired", "revoked"]
    admitted: bool
    runnable: bool
    newest: bool
    publisher: PrincipalId | None


@dataclass(frozen=True)
class ActBy:
    """Verified identity, original authority, request ID and act name for a catalog act."""

    subject: PrincipalId
    actor_chain: tuple[Actor, ...]
    authority: Mapping[str, JsonValue]
    request_id: str
    operation: str  # the published name of the act being audited, from the call

    @classmethod
    def from_call(cls, call: CallContext) -> "ActBy":
        """Keep the verified identity, original authority and act name for the audit row.

        Raises:
            ValueError: The call runs no operation, so its act cannot be audited.
        """
        return cls(
            subject=call.subject,
            actor_chain=call.actor_chain,
            authority=call.authority,
            request_id=call.request_id,
            operation=call.operation_name(),
        )


@dataclass(frozen=True)
class ListCursor:
    """Exclusive listing position in kind, item and version order."""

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
    """An expected catalog refusal with its code and structured details."""

    def __init__(self, code: str, reason: str | None, detail: Mapping[str, JsonValue]) -> None:
        super().__init__(code)
        self.code = code
        self.reason = reason
        self.detail = detail


class CatalogPort(Protocol):
    """Read and write tenant-scoped catalog versions and their search index."""

    async def navigate(
        self,
        tenant: TenantId,
        viewer: PrincipalId,
        mode: Literal["orient", "find", "describe"],
        request: Mapping[str, object],
    ) -> Mapping[str, object]:
        """Read a search snapshot or identify visible versions still missing from the index."""
        ...

    async def index_search(
        self,
        tenant: TenantId,
        viewer: PrincipalId,
        ref: Ref,
        digest: Hash,
        definitions_hash: str | None,
        docs: Sequence[Mapping[str, object]],
    ) -> bool:
        """Index the document only while its version and tool pin still match."""
        ...

    async def granted(self, tenant: TenantId, viewer: PrincipalId, kind: str, item: str) -> bool:
        """Check whether the viewer holds a grant for this item."""
        ...

    async def read(self, tenant: TenantId, viewer: PrincipalId, refs: Sequence[str]) -> CatalogRead:
        """Resolve all requested references together at one catalog generation."""
        ...

    async def put(
        self,
        tenant: TenantId,
        item: ItemFile,
        admitted: bool,
        audit: ActBy | None,
        replace: bool = False,
    ) -> PutResult:
        """Store the version and record the verified act when an audit identity is supplied."""
        ...

    async def set_state(
        self, tenant: TenantId, ref: Ref, state: Literal["retired", "revoked"], audit: ActBy
    ) -> StateResult:
        """Record an authorized lifecycle change to an exact version."""
        ...

    async def admit(self, tenant: TenantId, ref: Ref, audit: ActBy) -> AdmitResult:
        """Admit an exact active version, so that runs may use it, and record the act once."""
        ...

    async def approve_definitions(
        self,
        tenant: TenantId,
        ref: Ref,
        definitions: Sequence[ToolDefinition],
        definitions_hash: Hash,
        audit: ActBy,
    ) -> DefinitionsResult:
        """Store the approved tool definitions and record their hash."""
        ...

    async def list_rows(
        self,
        tenant: TenantId,
        kind: str | None,
        state: str | None,
        after: ListCursor | None,
        limit: int,
        viewer: PrincipalId,
    ) -> Sequence[ItemRow]:
        """List visible version summaries after the supplied cursor."""
        ...
