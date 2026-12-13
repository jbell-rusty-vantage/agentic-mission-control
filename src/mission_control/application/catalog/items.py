"""ItemStore reads, authored writes and the validated startup load (08, A1–A3)."""

import json
from collections.abc import Mapping, Sequence
from typing import Literal

from mission_control.application.catalog.catalog_surface import (
    ItemLine,
    ListItemsReply,
    ShowItemReply,
)
from mission_control.application.ports.catalog_port import (
    ActBy,
    AdmitResult,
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
    with_definitions,
)
from mission_control.domain.catalog.item_bodies import server_address, validate_body
from mission_control.domain.engine.canonical_json import write_canonical
from mission_control.domain.engine.compiler.compile_types import CatalogItem, CatalogSlice
from mission_control.domain.engine.compiler.manifest_types import Ref
from mission_control.domain.json_value import JsonValue
from mission_control.domain.surface.edge_types import CallContext, PrincipalId, TenantId
from mission_control.domain.surface.operation_spec import Page


class CatalogDefect(Exception):
    """The stored document violates the database contract."""


def stored_body(row: StoredItem) -> dict[str, JsonValue]:
    """Read the body of a stored document and verify its ref and envelope.

    Args:
        row: Stored catalog version.

    Returns:
        Validated body.

    Raises:
        CatalogDefect: Malformed stored document.
    """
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


def to_catalog_item(row: StoredItem) -> CatalogItem:
    """Build the compiler's catalog item from its stored version and tool pin.

    Args:
        row: Stored catalog version.

    Returns:
        Item with its lockable definitions.

    Raises:
        CatalogDefect: Malformed stored document.
    """
    return CatalogItem(
        ref=row.ref,
        hash=row.hash,
        state=row.state,
        admitted=row.admitted,
        runnable=row.runnable,
        granted=row.granted,
        body=stored_body(row),
        tool_definitions=lock_definitions(row.tool_definitions)
        if row.tool_definitions is not None
        else None,
        footprint=row.footprint,
    )


class ItemStore:
    """Read and change catalog items one version at a time.

    Catalog handlers use this store for reads, writes and lifecycle changes.
    The compiler and seal preparation read exact versions here. Publication
    stores a checked workflow, and API startup reads provider versions.
    CatalogPort stores the rows. RemoteServerProbe reads an MCP server's tools.
    Spec: 08 A1–A3.
    """

    def __init__(
        self,
        port: CatalogPort,
        probe: RemoteServerProbe,
        production: bool,
        tenant_owner: PrincipalId,
    ) -> None:
        self.port = port
        self.probe = probe
        self.production = production
        self.tenant_owner = tenant_owner

    async def read(
        self, tenant: TenantId, viewer: PrincipalId, refs: Sequence[Ref]
    ) -> CatalogSlice:
        """Resolve refs together at one visible catalog generation.

        Args:
            tenant: Tenant whose catalog is read.
            viewer: Principal whose grants determine visibility.
            refs: Exact or moving references to resolve.

        Returns:
            Resolved refs and catalog items.

        Raises:
            CatalogDefect: Malformed stored document.
        """
        asked = list(dict.fromkeys(refs))
        read = await self.port.read(tenant, viewer, asked)
        items = {row.ref: to_catalog_item(row) for row in read.items.values()}
        return CatalogSlice(read.generation, {ref: read.resolved[ref] for ref in asked}, items)

    async def _probe_tool_definitions(
        self, call: CallContext, file: ItemFile
    ) -> tuple[ToolDefinition, ...]:
        url, headers = server_address(file)
        try:
            return await self.probe.served(call.tenant, url, headers)
        except ProbeFailed as error:
            raise CatalogRefused(
                "REMOTE_SERVER_UNREADABLE", error.reason, {"ref": file.ref}
            ) from error

    async def _require_scoped_grant(self, call: CallContext, file: ItemFile) -> None:
        if call.authority_reader.is_scoped and not await self.port.granted(
            call.tenant, call.catalog_viewer, file.kind, file.item
        ):
            raise CatalogRefused("ITEM_NOT_FOUND", None, {"ref": file.ref})

    async def put_published_workflow(
        self, call: CallContext, ref: str, body: Mapping[str, JsonValue]
    ) -> PutResult:
        """Store an admitted workflow version on behalf of its publisher.

        Args:
            call: Verified caller and tenant.
            ref: Reference of the requested item.
            body: Published workflow body.

        Returns:
            Stored workflow version and generation.

        Raises:
            ItemRefused: Invalid document or KIND_NOT_AUTHORED.
        """
        file = read_item_file(write_canonical({"ref": ref, "body": body}))
        if file.kind != "workflow" or call.actor_chain[-1].kind != "person":
            raise ItemRefused("KIND_NOT_AUTHORED", "published", {"kind": file.kind})
        await self._require_scoped_grant(call, file)
        return await self.port.put(call.tenant, file, True, ActBy.from_call(call))

    async def put(self, call: CallContext, document: bytes) -> PutResult:
        """Validate and store one authored version, probing unpinned MCP tools.

        Args:
            call: Verified caller and tenant.
            document: Serialized item document.

        Returns:
            Stored version and generation.

        Raises:
            ItemRefused: Invalid document or KIND_NOT_AUTHORED.
        """
        file = read_item_file(document)
        await self._require_scoped_grant(call, file)
        if file.kind in NOT_AUTHORED:
            raise ItemRefused("KIND_NOT_AUTHORED", NOT_AUTHORED[file.kind], {"kind": file.kind})
        if file.kind == "mcp_server" and file.tool_definitions is None:
            file = with_definitions(file, await self._probe_tool_definitions(call, file))
        validate_body(file, self.production)
        return await self.port.put(
            call.tenant, file, call.actor_chain[-1].kind == "person", ActBy.from_call(call)
        )

    async def _read_exact_or_moving(
        self, call: CallContext, ref: str, *, exact: bool = True
    ) -> tuple[str, StoredItem]:
        if exact:
            parsed = parse_ref(ref)
            if parsed is None or parsed.moving:
                raise ItemRefused("ITEM_INVALID", "bad_ref")
        read = await self.port.read(call.tenant, call.catalog_viewer, [ref])
        resolved = read.resolved.get(ref)
        if resolved is None:
            raise CatalogRefused("ITEM_NOT_FOUND", None, {"ref": ref})
        return read.generation, read.items[resolved]

    def _require_permission(
        self,
        act: Literal["retire", "revoke", "approve", "admit"],
        call: CallContext,
        ref: str,
        publisher: PrincipalId | None,
    ) -> None:
        refusal = act_refusal(act, call.subject, publisher, self.tenant_owner)
        if refusal:
            raise CatalogRefused("ITEM_ACT_REFUSED", refusal, {"ref": ref})

    async def retire(self, call: CallContext, ref: str) -> StateResult:
        """Retire an exact version as its publisher or the tenant owner.

        Args:
            call: Verified caller and tenant.
            ref: Reference of the requested item.

        Returns:
            Retired version and whether its state changed.

        Raises:
            CatalogRefused: ITEM_NOT_FOUND or ITEM_ACT_REFUSED.
        """
        _, row = await self._read_exact_or_moving(call, ref)
        self._require_permission("retire", call, ref, row.publisher)
        return await self.port.set_state(call.tenant, row.ref, "retired", ActBy.from_call(call))

    async def revoke(self, call: CallContext, ref: str) -> StateResult:
        """Revoke an exact version after checking the subject's permission.

        Args:
            call: Verified caller and tenant.
            ref: Reference of the requested item.

        Returns:
            Revoked version and whether its state changed.

        Raises:
            CatalogRefused: ITEM_NOT_FOUND or ITEM_ACT_REFUSED.
        """
        _, row = await self._read_exact_or_moving(call, ref)
        self._require_permission("revoke", call, ref, row.publisher)
        return await self.port.set_state(call.tenant, row.ref, "revoked", ActBy.from_call(call))

    async def admit(self, call: CallContext, ref: str) -> AdmitResult:
        """Admit an exact version an agent put or imported, as its publisher or the tenant owner.

        Only a person admits: the operation is person-only, and the contract function refuses a
        caller whose last actor is not a person.

        Args:
            call: Verified caller and tenant.
            ref: Reference of the requested item.

        Returns:
            Admitted version and whether this call admitted it.

        Raises:
            CatalogRefused: ITEM_NOT_FOUND, ITEM_ACT_REFUSED or ITEM_STATE_REFUSED.
        """
        _, row = await self._read_exact_or_moving(call, ref)
        self._require_permission("admit", call, ref, row.publisher)
        return await self.port.admit(call.tenant, row.ref, ActBy.from_call(call))

    async def approve_tools(self, call: CallContext, ref: str) -> DefinitionsResult:
        """Approve the definitions currently served by an exact MCP server version.

        Args:
            call: Verified caller and tenant.
            ref: Reference of the requested item.

        Returns:
            Approved definition hash and generation.

        Raises:
            CatalogRefused: Item unavailable, permission denied, or server unreadable.
        """
        self._require_permission("approve", call, ref, None)
        _, row = await self._read_exact_or_moving(call, ref)
        parts = parse_ref(ref)
        if parts is None or parts.kind != "mcp_server":
            raise CatalogRefused(
                "ITEM_KIND_MISMATCH", None, {"ref": ref, "kind": ref.partition(":")[0]}
            )
        file = ItemFile(
            ref=row.ref,
            kind="mcp_server",
            item=parts.item,
            version=parts.version,
            body=stored_body(row),
            runnable=row.runnable,
            tool_definitions=row.tool_definitions,
            document=row.document,
            hash=row.hash,
            definitions_hash=row.definitions_hash,
        )
        served = await self._probe_tool_definitions(call, file)
        validate_body(with_definitions(file, served), self.production)
        return await self.port.approve_definitions(
            call.tenant, row.ref, served, definitions_hash(served), ActBy.from_call(call)
        )

    async def show(self, call: CallContext, ref: str, budget: int) -> ShowItemReply:
        """Read a visible version and bound its body and tool names.

        Args:
            call: Verified caller and tenant.
            ref: Reference of the requested item.
            budget: Maximum characters of body text.

        Returns:
            Bounded item details and omitted sizes.

        Raises:
            ItemRefused: ITEM_INVALID for an unsupported budget.
        """
        generation, row = await self._read_exact_or_moving(call, ref, exact=False)
        body = write_canonical(stored_body(row)).decode("utf-8")
        names = sorted(tool.name for tool in row.tool_definitions or ())
        return ShowItemReply(
            ref=ref,
            exact=row.ref,
            hash=row.hash,
            state=row.state,
            admitted=row.admitted,
            runnable=row.runnable,
            granted=row.granted,
            generation=generation,
            definitions_hash=row.definitions_hash,
            tools=tuple(names[:SHOWN_TOOLS]),
            tools_omitted=max(0, len(names) - SHOWN_TOOLS),
            body=body[:budget],
            characters=len(body),
            omitted=max(0, len(body) - budget),
        )

    async def list_versions(
        self, call: CallContext, kind: str | None, state: str | None, after: str | None, limit: int
    ) -> ListItemsReply:
        """Return a page of visible versions after an optional exact cursor.

        Args:
            call: Verified caller and tenant.
            kind: Item kind to select.
            state: Lifecycle state to select.
            after: Last exact ref of the preceding page.
            limit: Maximum number of versions to return.

        Returns:
            Version lines and continuation ref.

        Raises:
            ItemRefused: ITEM_INVALID for an invalid filter, cursor or limit.
        """
        rows = await self.port.list_rows(
            call.tenant,
            kind,
            state,
            ListCursor.after(after) if after is not None else None,
            limit + 1,
            call.catalog_viewer,
        )
        lines = tuple(
            ItemLine(
                ref=row.ref,
                state=row.state,
                admitted=row.admitted,
                runnable=row.runnable,
                newest=row.newest,
            )
            for row in rows[:limit]
        )
        more = len(rows) > limit
        return ListItemsReply(
            lines=lines,
            page=Page(next=lines[-1].ref if more else None, returned=len(lines), more=more),
        )

    async def all_of_kind(
        self, tenant: TenantId, viewer: PrincipalId, kind: ItemKind
    ) -> Sequence[CatalogItem]:
        """Read all visible versions of one kind at a consistent generation.

        Args:
            tenant: Tenant whose catalog is read.
            viewer: Principal whose grants determine visibility.
            kind: Item kind to select.

        Returns:
            Versions visible to this viewer.

        Raises:
            CatalogDefect: The generation changed between batches.
        """
        after = None
        refs: list[Ref] = []
        while True:
            rows = await self.port.list_rows(tenant, kind, None, after, KIND_PAGE, viewer)
            refs.extend(row.ref for row in rows)
            if len(rows) < KIND_PAGE:
                break
            after = ListCursor.after(rows[-1].ref)
        items: list[CatalogItem] = []
        generation = None
        for start in range(0, len(refs), MAX_REFS):
            batch = await self.read(tenant, viewer, refs[start : start + MAX_REFS])
            if generation is not None and generation != batch.generation:
                raise CatalogDefect("catalog changed while listing items of a kind")
            generation = batch.generation
            items.extend(batch.items.values())
        return tuple(items)
