"""The scoped PostgreSQL catalog (08, sections 7.3 and 8)."""

import asyncio
import json
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Literal
from uuid import UUID

import asyncpg
from pydantic import TypeAdapter

from mission_control.adapters.postgres.scope import LoginPool, Scope
from mission_control.adapters.postgres.wrappers import functions, reads
from mission_control.application.ports.catalog_port import (
    ActBy,
    AdmitResult,
    CatalogRead,
    CatalogRefused,
    DefinitionsResult,
    ItemRow,
    ListCursor,
    PutResult,
    StateResult,
    StoredItem,
)
from mission_control.domain.agents.remote_definitions import definitions_hash as hash_definitions
from mission_control.domain.catalog.catalog_items import ItemFile, ToolDefinition
from mission_control.domain.catalog.component_discovery import SEARCH_VERSION
from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.engine.compiler.manifest_types import Ref
from mission_control.domain.launch.launch_ids import audit_row_id_for
from mission_control.domain.surface.edge_types import JsonValue, PrincipalId, TenantId
from mission_control.domain.surface.surface_generator import to_json


@contextmanager
def _catalog_guards() -> Iterator[None]:
    try:
        yield
    except asyncpg.PostgresError as error:
        if getattr(error, "sqlstate", None) not in {"MC801", "MC802", "MC803", "MC804", "MC805"}:
            raise
        detail = json.loads(error.detail)
        raise CatalogRefused(error.message, detail.get("reason"), detail) from error


def _act(
    tenant: TenantId, audit: ActBy | None
) -> tuple[str | None, UUID | None, UUID | None, JsonValue, JsonValue, str | None]:
    """A catalog act's six audit fields, as the contract's functions take them (the operation's
    name first); six `None`s for a write no act makes, the seed loader's."""
    if audit is None:
        return None, None, None, None, None, None
    return (
        audit.operation,
        audit_row_id_for(tenant, audit.operation, audit.request_id),
        audit.subject,
        to_json(audit.actor_chain),
        to_json(audit.authority),
        audit.request_id,
    )


class PostgresCatalog:
    def __init__(self, pool: LoginPool) -> None:
        self.pool = pool
        self._scopes: dict[TenantId, Scope] = {}
        self._scope_lock = asyncio.Lock()

    async def _scope(self, tenant: TenantId) -> Scope:
        if tenant in self._scopes:
            return self._scopes[tenant]
        async with self._scope_lock:
            if tenant not in self._scopes:
                application = await functions.tenant_application(self.pool, tenant)
                self._scopes[tenant] = Scope(tenant, application)
            return self._scopes[tenant]

    async def navigate(
        self,
        tenant: TenantId,
        viewer: PrincipalId,
        mode: Literal["orient", "find", "describe"],
        request: Mapping[str, object],
    ) -> Mapping[str, object]:
        read = {
            "orient": functions.catalog_orient,
            "find": functions.catalog_find,
            "describe": functions.catalog_describe,
        }[mode]
        with _catalog_guards():
            result = await read(
                self.pool, await self._scope(tenant), tenant, viewer, to_json(request)
            )
        return TypeAdapter(dict[str, object]).validate_python(result)

    async def index_search(
        self,
        tenant: TenantId,
        viewer: PrincipalId,
        ref: Ref,
        digest: Hash,
        definitions_hash: str | None,
        docs: Sequence[Mapping[str, object]],
    ) -> bool:
        with _catalog_guards():
            result = await functions.index_catalog_search(
                self.pool,
                await self._scope(tenant),
                tenant,
                viewer,
                ref,
                digest,
                definitions_hash,
                {"version": SEARCH_VERSION, "docs": to_json(docs)},
            )
        return bool(result)

    async def granted(self, tenant: TenantId, viewer: PrincipalId, kind: str, item: str) -> bool:
        return bool(
            await functions.catalog_item_granted(
                self.pool, await self._scope(tenant), tenant, viewer, kind, item
            )
        )

    async def read(self, tenant: TenantId, viewer: PrincipalId, refs: Sequence[str]) -> CatalogRead:
        with _catalog_guards():
            result = await functions.read_catalog_items(
                self.pool, await self._scope(tenant), tenant, viewer, list(refs)
            )
        items = {}
        for ref, values in result["items"].items():
            values["publisher"] = values.pop("publisher_id")
            items[Ref(ref)] = TypeAdapter(StoredItem).validate_python(values)
        return CatalogRead(result["generation"], result["resolved"], items)

    async def put(
        self,
        tenant: TenantId,
        item: ItemFile,
        admitted: bool,
        audit: ActBy | None,
        replace: bool = False,
    ) -> PutResult:
        definitions = item.tool_definitions
        with _catalog_guards():
            result = await functions.put_catalog_item(
                self.pool,
                await self._scope(tenant),
                tenant,
                item.ref,
                item.hash,
                item.document.decode("utf-8"),
                admitted,
                item.runnable,
                to_json(definitions),
                hash_definitions(definitions) if definitions is not None else None,
                *_act(tenant, audit),
                replace,
            )
        return TypeAdapter(PutResult).validate_python(result)

    async def set_state(
        self, tenant: TenantId, ref: Ref, state: Literal["retired", "revoked"], audit: ActBy
    ) -> StateResult:
        with _catalog_guards():
            result = await functions.set_catalog_item_state(
                self.pool,
                await self._scope(tenant),
                tenant,
                ref,
                state,
                *_act(tenant, audit),
            )
        return TypeAdapter(StateResult).validate_python(result)

    async def admit(self, tenant: TenantId, ref: Ref, audit: ActBy) -> AdmitResult:
        with _catalog_guards():
            result = await functions.admit_catalog_item(
                self.pool, await self._scope(tenant), tenant, ref, *_act(tenant, audit)
            )
        return TypeAdapter(AdmitResult).validate_python(result)

    async def approve_definitions(
        self,
        tenant: TenantId,
        ref: Ref,
        definitions: Sequence[ToolDefinition],
        definitions_hash: Hash,
        audit: ActBy,
    ) -> DefinitionsResult:
        digest = hash_definitions(definitions)
        if digest != definitions_hash:
            raise ValueError("The definitions hash differs from the canonical definitions")
        with _catalog_guards():
            result = await functions.approve_item_definitions(
                self.pool,
                await self._scope(tenant),
                tenant,
                ref,
                to_json(definitions),
                digest,
                *_act(tenant, audit),
            )
        return TypeAdapter(DefinitionsResult).validate_python(result)

    async def list_rows(
        self,
        tenant: TenantId,
        kind: str | None,
        state: str | None,
        after: ListCursor | None,
        limit: int,
        viewer: PrincipalId,
    ) -> Sequence[ItemRow]:
        rows = await reads.list_catalog_items(
            self.pool,
            await self._scope(tenant),
            tenant,
            kind,
            state,
            after.kind if after else None,
            after.item if after else None,
            after.version_key if after else None,
            limit,
            viewer,
        )
        return [
            TypeAdapter(ItemRow).validate_python(
                {
                    "ref": row.ref,
                    "version_key": row.version_key,
                    "state": row.state,
                    "admitted": row.admitted,
                    "runnable": row.runnable,
                    "newest": row.newest,
                    "publisher": row.publisher_id,
                }
            )
            for row in rows
        ]
