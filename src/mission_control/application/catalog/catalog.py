"""Catalog reads, authored writes and the validated startup load (08, A1–A3)."""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from mission_control.application.catalog.catalog_types import (
    ItemLine,
    ListItemsReply,
    ShowItemReply,
)
from mission_control.application.ports.catalog_port import (
    ActBy,
    CatalogPort,
    CatalogRefused,
    DefinitionsResult,
    ListCursor,
    PutResult,
    StateResult,
    StoredItem,
)
from mission_control.application.ports.remote_server_port import RemoteServerProbe
from mission_control.domain.agents.remote_definitions import (
    ProbeFailed,
    definitions_hash,
    lock_definitions,
)
from mission_control.domain.catalog.catalog_items import (
    ITEM_KINDS,
    KIND_PAGE,
    MAX_REFS,
    NOT_AUTHORED,
    SHOWN_TOOLS,
    ItemFile,
    ItemKind,
    ItemRefused,
    ToolDefinition,
    act_refusal,
    parse_ref,
    read_item_file,
    version_key,
    with_definitions,
)
from mission_control.domain.catalog.component_discovery import discoverable, search_docs
from mission_control.domain.catalog.item_bodies import server_address, validate_body
from mission_control.domain.engine.canonical_json import write_canonical
from mission_control.domain.engine.compiler.compile_types import CatalogItem, CatalogSlice
from mission_control.domain.engine.compiler.manifest_types import Ref
from mission_control.domain.json_value import JsonValue
from mission_control.domain.search.provider_table import ProviderTable
from mission_control.domain.surface.edge_types import CallContext, PrincipalId, TenantId

SHIPPED_SEED_DIR = Path(__file__).resolve().parents[1] / "authoring" / "seed_items"


class CatalogDefect(Exception):
    """The stored document violates the database contract."""


class ShippedInvalid(Exception):
    def __init__(self, path: str, reason: str) -> None:
        super().__init__(path, reason)
        self.path = path
        self.reason = reason


@dataclass(frozen=True)
class ShippedLoad:
    files: int
    created: int
    generation: str


def _body(row: StoredItem) -> dict[str, JsonValue]:
    try:
        parsed = json.loads(row.document)
    except (ValueError, UnicodeError) as exc:
        raise CatalogDefect("document", row.ref) from exc
    if (
        not isinstance(parsed, dict)
        or set(parsed) != {"body", "ref"}
        or parsed["ref"] != row.ref
        or not isinstance(parsed["body"], dict)
    ):
        raise CatalogDefect("document", row.ref)
    body: dict[str, JsonValue] = parsed["body"]
    return body


def _catalog_item(row: StoredItem) -> CatalogItem:
    return CatalogItem(
        row.ref,
        row.hash,
        row.state,
        row.admitted,
        row.runnable,
        row.granted,
        _body(row),
        lock_definitions(row.tool_definitions) if row.tool_definitions is not None else None,
        row.footprint,
    )


def act_by(call: CallContext) -> ActBy:
    return ActBy(call.subject, call.actor_chain, call.authority, call.request_id)


def _cursor(ref: str) -> ListCursor:
    parts = parse_ref(ref)
    if parts is None or parts.moving:
        raise ItemRefused("ITEM_INVALID", "after")
    return ListCursor(parts.kind, parts.item, version_key(parts.version))


class Catalog:
    def __init__(
        self,
        port: CatalogPort,
        probe: RemoteServerProbe,
        production: bool,
        owner: PrincipalId,
        provider_table: ProviderTable | None = None,
    ) -> None:
        self.port = port
        self.probe = probe
        self.production = production
        self.owner = owner
        self.provider_table = provider_table

    async def navigate(
        self,
        tenant: TenantId,
        principal: PrincipalId,
        mode: Literal["orient", "find", "describe"],
        request: Mapping[str, object],
    ) -> Mapping[str, object]:
        """One search read; a visible item without index rows is indexed, then asked again."""
        missed = 0
        while True:
            page = await self.port.navigate(tenant, principal, mode, request)
            missing = page.get("missing")
            if not isinstance(missing, list):
                return page
            read = await self.port.read(tenant, principal, missing)
            indexed = False
            for stored in read.items.values():
                row = _catalog_item(stored)
                if not discoverable(row):
                    continue
                pin = (row.tool_definitions or {}).get("hash")
                if pin != stored.definitions_hash:
                    raise CatalogDefect("stored tool definitions differ from their pin", row.ref)
                written = await self.port.index_search(
                    tenant,
                    principal,
                    row.ref,
                    row.hash,
                    stored.definitions_hash,
                    search_docs(row, self.provider_table),
                )
                indexed = indexed or written
            # Revocation or a concurrent publisher can move a pin after it was read. Each
            # retry asks PostgreSQL for a new scoped snapshot; an unchanged ref can have a new pin.
            missed = 0 if indexed else missed + 1
            if missed >= 3:
                raise CatalogRefused("CATALOG_STAMP_CHANGED", None, {"pointer": "/stamp"})

    async def read_items(
        self, tenant: TenantId, owner: PrincipalId, refs: Sequence[Ref]
    ) -> CatalogSlice:
        asked = list(dict.fromkeys(refs))
        read = await self.port.read(tenant, owner, asked)
        items = {row.ref: _catalog_item(row) for row in read.items.values()}
        return CatalogSlice(read.generation, {r: read.resolved[r] for r in asked}, items)

    async def _served(self, call: CallContext, file: ItemFile) -> tuple[ToolDefinition, ...]:
        url, headers = server_address(file)
        try:
            return await self.probe.served(call.tenant, url, headers)
        except ProbeFailed as error:
            raise CatalogRefused(
                "REMOTE_SERVER_UNREADABLE", error.reason, {"ref": file.ref}
            ) from error

    async def publish_workflow(
        self, call: CallContext, ref: str, body: Mapping[str, JsonValue]
    ) -> PutResult:
        file = read_item_file(write_canonical({"ref": ref, "body": body}))
        if file.kind != "workflow" or call.actor_chain[-1].kind != "person":
            raise ItemRefused("KIND_NOT_AUTHORED", "published", {"kind": file.kind})
        if call.authority.get("grant") == "scoped" and not await self.port.granted(
            call.tenant, call.catalog_principal, file.kind, file.item
        ):
            raise CatalogRefused("ITEM_NOT_FOUND", None, {"ref": file.ref})
        return await self.port.put(call.tenant, file, True, act_by(call))

    async def put_item(self, call: CallContext, document: bytes) -> PutResult:
        file = read_item_file(document)
        if call.authority.get("grant") == "scoped" and not await self.port.granted(
            call.tenant, call.catalog_principal, file.kind, file.item
        ):
            raise CatalogRefused("ITEM_NOT_FOUND", None, {"ref": file.ref})
        if file.kind in NOT_AUTHORED:
            raise ItemRefused("KIND_NOT_AUTHORED", NOT_AUTHORED[file.kind], {"kind": file.kind})
        if file.kind == "mcp_server" and file.tool_definitions is None:
            file = with_definitions(file, await self._served(call, file))
        validate_body(file, self.production)
        return await self.port.put(
            call.tenant, file, call.actor_chain[-1].kind == "person", act_by(call)
        )

    async def _row(
        self, call: CallContext, ref: str, *, exact: bool = True
    ) -> tuple[str, StoredItem]:
        if exact:
            parsed = parse_ref(ref)
            if parsed is None or parsed.moving:
                raise ItemRefused("ITEM_INVALID", "bad_ref")
        read = await self.port.read(call.tenant, call.catalog_principal, [ref])
        resolved = read.resolved.get(ref)
        if resolved is None:
            raise CatalogRefused("ITEM_NOT_FOUND", None, {"ref": ref})
        return read.generation, read.items[resolved]

    def _authorize(
        self,
        act: Literal["retire", "revoke", "approve"],
        call: CallContext,
        ref: str,
        publisher: PrincipalId | None,
    ) -> None:
        refusal = act_refusal(act, call.subject, publisher, self.owner)
        if refusal:
            raise CatalogRefused("ITEM_ACT_REFUSED", refusal, {"ref": ref})

    async def retire_item(self, call: CallContext, ref: str) -> StateResult:
        _, row = await self._row(call, ref)
        self._authorize("retire", call, ref, row.publisher)
        return await self.port.set_state(call.tenant, row.ref, "retired", act_by(call))

    async def revoke_item(self, call: CallContext, ref: str) -> StateResult:
        _, row = await self._row(call, ref)
        self._authorize("revoke", call, ref, row.publisher)
        return await self.port.set_state(call.tenant, row.ref, "revoked", act_by(call))

    async def approve_definitions(self, call: CallContext, ref: str) -> DefinitionsResult:
        self._authorize("approve", call, ref, None)
        _, row = await self._row(call, ref)
        parts = parse_ref(ref)
        if parts is None or parts.kind != "mcp_server":
            raise CatalogRefused(
                "ITEM_KIND_MISMATCH", None, {"ref": ref, "kind": ref.partition(":")[0]}
            )
        file = ItemFile(
            row.ref,
            "mcp_server",
            parts.item,
            parts.version,
            _body(row),
            row.runnable,
            row.tool_definitions,
            row.document,
            row.hash,
            row.definitions_hash,
        )
        served = await self._served(call, file)
        validate_body(with_definitions(file, served), self.production)
        return await self.port.approve_definitions(
            call.tenant, row.ref, served, definitions_hash(served), act_by(call)
        )

    async def show_item(self, call: CallContext, ref: str, budget: int) -> ShowItemReply:
        from mission_control.application.catalog.catalog_types import REPLY_BUDGETS

        if budget not in REPLY_BUDGETS:
            raise ItemRefused("ITEM_INVALID", "budget")
        gen, row = await self._row(call, ref, exact=False)
        body = write_canonical(_body(row)).decode("utf-8")
        names = sorted(t.name for t in row.tool_definitions or ())
        return ShowItemReply(
            ref,
            row.ref,
            row.hash,
            row.state,
            row.admitted,
            row.runnable,
            row.granted,
            gen,
            row.definitions_hash,
            tuple(names[:SHOWN_TOOLS]),
            max(0, len(names) - SHOWN_TOOLS),
            body[:budget],
            len(body),
            max(0, len(body) - budget),
        )

    async def list_items(
        self, call: CallContext, kind: str | None, state: str | None, after: str | None, limit: int
    ) -> ListItemsReply:
        from mission_control.application.catalog.catalog_types import PAGE_SIZES

        if kind is not None and kind not in ITEM_KINDS:
            raise ItemRefused("ITEM_INVALID", "kind")
        if state is not None and state not in ("active", "retired", "revoked"):
            raise ItemRefused("ITEM_INVALID", "state")
        if limit not in PAGE_SIZES:
            raise ItemRefused("ITEM_INVALID", "limit")
        rows = await self.port.list(
            call.tenant,
            kind,
            state,
            _cursor(after) if after is not None else None,
            limit + 1,
            call.catalog_principal,
        )
        lines = tuple(
            ItemLine(row.ref, row.state, row.admitted, row.runnable, row.newest)
            for row in rows[:limit]
        )
        more = len(rows) > limit
        return ListItemsReply(lines, len(lines), more, lines[-1].ref if more else None)

    async def items_of_kind(
        self, tenant: TenantId, owner: PrincipalId, kind: ItemKind
    ) -> Sequence[CatalogItem]:
        after = None
        refs: list[Ref] = []
        while True:
            rows = await self.port.list(tenant, kind, None, after, KIND_PAGE, owner)
            refs.extend(row.ref for row in rows)
            if len(rows) < KIND_PAGE:
                break
            after = _cursor(rows[-1].ref)
        items: list[CatalogItem] = []
        generation = None
        for start in range(0, len(refs), MAX_REFS):
            batch = await self.read_items(tenant, owner, refs[start : start + MAX_REFS])
            if generation is not None and generation != batch.generation:
                raise CatalogDefect("catalog changed while listing items of a kind")
            generation = batch.generation
            items.extend(batch.items.values())
        return tuple(items)

    async def load_shipped(self, tenant: TenantId, directories: Sequence[Path]) -> ShippedLoad:
        effective: dict[Ref, tuple[str, ItemFile]] = {}
        for directory in directories:
            if not directory.is_dir():
                raise ShippedInvalid(str(directory), "path")
            paths = sorted(
                (p for p in directory.rglob("*") if p.is_file()),
                key=lambda path: path.relative_to(directory).as_posix(),
            )
            for path in paths:
                relative = path.relative_to(directory).as_posix()
                parts = parse_ref(relative.removesuffix(".yaml").replace("/", ":", 1))
                if not relative.endswith(".yaml") or parts is None or parts.moving:
                    raise ShippedInvalid(relative, "path")
                try:
                    file = read_item_file(path.read_bytes(), path=relative)
                    if file.kind == "mcp_server" and file.tool_definitions is None:
                        raise ShippedInvalid(relative, "definitions")
                    if (
                        self.production
                        and file.kind == "model"
                        and file.body.get("kind") == "scripted"
                    ):
                        continue
                    validate_body(file, self.production)
                except ItemRefused as error:
                    raise ShippedInvalid(relative, error.reason) from error
                effective[file.ref] = relative, file
        created = 0
        generation = None
        for relative, file in effective.values():
            try:
                result = await self.port.put(tenant, file, True, None, replace=not self.production)
            except CatalogRefused as error:
                if error.code != "ITEM_VERSION_EXISTS":
                    raise
                raise ShippedInvalid(relative, "version_exists") from error
            created += result.created
            generation = result.generation
        if generation is None:
            generation = (await self.port.read(tenant, self.owner, [])).generation
        return ShippedLoad(len(effective), created, generation)
