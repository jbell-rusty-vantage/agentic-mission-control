"""Bounded catalog discovery reads shared by the generated authoring surfaces."""

import json
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256

from mission_control.application.catalog.catalog import Catalog
from mission_control.application.ports.catalog_port import CatalogRefused
from mission_control.domain.catalog.catalog_items import ITEM_KINDS, ItemRefused
from mission_control.domain.catalog.component_discovery import (
    Component,
    components,
    discoverable,
    ranked,
    stamp,
)
from mission_control.domain.engine.compiler.compile_types import CatalogItem
from mission_control.domain.engine.compiler.manifest_types import Ref
from mission_control.domain.surface.edge_types import CallContext
from mission_control.release import RELEASE


@dataclass(frozen=True)
class OrientRequest:
    pass


@dataclass(frozen=True)
class KindCount:
    kind: str
    count: int


@dataclass(frozen=True)
class OrientReply:
    caller: str
    stamp: str
    counts: tuple[KindCount, ...]
    release: str
    provider_table: str


@dataclass(frozen=True)
class FindRequest:
    query: str
    kind: str | None = None
    provider: str | None = None
    limit: int = 10
    after: str | None = None
    stamp: str | None = None


@dataclass(frozen=True)
class Match:
    ref: str
    line: str
    basis: str
    hash: str
    definitions_hash: str | None


@dataclass(frozen=True)
class FindReply:
    stamp: str
    results: tuple[Match, ...]
    total: int
    next: str | None


@dataclass(frozen=True)
class DescribeRequest:
    ref: str
    stamp: str
    offset: int = 0


@dataclass(frozen=True)
class DescribeReply:
    stamp: str
    component: Component
    body: str
    omitted: int


class Navigation:
    def __init__(self, catalog: Catalog, provider_version: str):
        self.catalog = catalog
        self.provider_version = provider_version

    async def snapshot(self, call: CallContext) -> tuple[str, tuple[Component, ...]]:
        caller = call.actor_chain[-1].principal
        principal = call.catalog_principal
        head = (await self.catalog.read_items(call.tenant, principal, ())).generation
        rows: list[CatalogItem] = []
        for kind in ITEM_KINDS:
            rows.extend(await self.catalog.items_of_kind(call.tenant, call.catalog_principal, kind))
        if head != (await self.catalog.read_items(call.tenant, principal, ())).generation:
            raise ItemRefused("ITEM_INVALID", "after")
        entries = components(rows)
        return stamp(
            str(call.tenant), str(caller), str(principal), RELEASE, self.provider_version, head
        ), entries

    async def orient(self, call: CallContext, request: OrientRequest) -> OrientReply:
        identity, entries = await self.snapshot(call)
        return OrientReply(
            str(call.actor_chain[-1].principal),
            identity,
            tuple(
                KindCount(key, count)
                for key, count in sorted(Counter(row.kind for row in entries).items())
            ),
            RELEASE,
            self.provider_version,
        )

    async def find(self, call: CallContext, request: FindRequest) -> FindReply:
        if not 1 <= request.limit <= 10 or len(request.query) > 300:
            raise ItemRefused("ITEM_INVALID", "limit")
        identity, entries = await self.snapshot(call)
        if request.after and request.stamp is None:
            raise ItemRefused("ITEM_INVALID", "after")
        if request.stamp is not None and identity != request.stamp:
            raise CatalogRefused("CATALOG_STAMP_CHANGED", None, {"pointer": "/stamp"})
        candidates = ranked(entries, request.query, request.kind, request.provider)

        def cursor(ref: str) -> str:
            fields = [identity, request.query, request.kind, request.provider, ref]
            return sha256(json.dumps(fields, ensure_ascii=False).encode()).hexdigest()

        start = 0
        if request.after is not None:
            for index, (candidate, _) in enumerate(candidates):
                if cursor(candidate.ref) == request.after:
                    start = index + 1
                    break
            else:
                raise ItemRefused("ITEM_INVALID", "after")
        results = tuple(
            Match(
                row.ref,
                f"{row.title} — {row.purpose}"[: max(0, 298 - len(row.ref))],
                basis[:160],
                row.hash,
                row.definitions_hash,
            )
            for row, basis in candidates[start : start + request.limit]
        )
        more = start + len(results) < len(candidates)
        return FindReply(
            identity, results, len(candidates), cursor(results[-1].ref) if more else None
        )

    async def describe(self, call: CallContext, request: DescribeRequest) -> DescribeReply:
        identity, entries = await self.snapshot(call)
        component = next((row for row in entries if row.ref == request.ref), None)
        if component is None:
            raise CatalogRefused("ITEM_NOT_FOUND", None, {"ref": request.ref})
        if request.stamp != identity:
            raise CatalogRefused("CATALOG_STAMP_CHANGED", None, {"pointer": "/stamp"})
        read = await self.catalog.read_items(
            call.tenant, call.catalog_principal, [Ref(component.item)]
        )
        item = read.items.get(Ref(component.item))
        if item is None or item.hash != component.hash or not discoverable(item):
            raise CatalogRefused("ITEM_NOT_FOUND", None, {"ref": request.ref})
        detail = item.body
        if component.kind == "tool":
            definitions = item.tool_definitions or {}
            if definitions.get("hash") != component.definitions_hash:
                raise CatalogRefused("ITEM_NOT_FOUND", None, {"ref": request.ref})
            tools = definitions.get("tools")
            detail = (
                next(tool for tool in tools if tool["name"] == component.title)
                if isinstance(tools, list)
                else {}
            )
        elif component.kind == "feature":
            features = item.body.get("features")
            detail = (
                next(
                    row
                    for row in features
                    if isinstance(row, dict) and row.get("key") == component.title
                )
                if isinstance(features, list)
                else {}
            )
        body = json.dumps(detail, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        if not 0 <= request.offset <= len(body):
            raise ItemRefused("ITEM_INVALID", "after")
        page = body[request.offset : request.offset + 2000]
        return DescribeReply(identity, component, page, len(body) - request.offset - len(page))
