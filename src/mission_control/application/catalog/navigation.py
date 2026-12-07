"""Bounded catalog discovery reads shared by the generated authoring surfaces."""

import json
from dataclasses import dataclass
from hashlib import sha256
from typing import Any

from mission_control.application.catalog.catalog import Catalog
from mission_control.application.ports.catalog_port import CatalogRefused
from mission_control.domain.catalog.catalog_items import ItemRefused
from mission_control.domain.catalog.component_discovery import (
    Component,
    normalize,
    stamp,
)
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

    async def _page(self, call: CallContext, **query: object) -> tuple[str, Any]:
        principal = call.catalog_principal
        page = await self.catalog.navigate(call.tenant, principal, query)
        identity = stamp(
            str(call.tenant),
            str(call.actor_chain[-1].principal),
            str(principal),
            RELEASE,
            self.provider_version,
            str(page["generation"]),
        )
        return identity, page["reply"]

    async def orient(self, call: CallContext, request: OrientRequest) -> OrientReply:
        identity, page = await self._page(call, mode="orient")
        return OrientReply(
            str(call.actor_chain[-1].principal),
            identity,
            tuple(KindCount(key, count) for key, count in sorted(page["counts"].items())),
            RELEASE,
            self.provider_version,
        )

    async def find(self, call: CallContext, request: FindRequest) -> FindReply:
        if not 1 <= request.limit <= 10 or len(request.query) > 300:
            raise ItemRefused("ITEM_INVALID", "limit")
        if request.after is not None and request.stamp is None:
            raise ItemRefused("ITEM_INVALID", "after")

        def prefix(identity: str | None) -> str:
            return (
                json.dumps(
                    [identity, request.query, request.kind, request.provider], ensure_ascii=False
                )[:-1]
                + ", "
            )

        normal = normalize(request.query)
        identity, page = await self._page(
            call,
            mode="find",
            normal=normal,
            terms=sorted(set(normal.split())),
            fold=request.query.casefold(),
            browse=not request.query.strip(),
            kind=request.kind,
            provider=normalize(request.provider) if request.provider is not None else None,
            limit=request.limit,
            after=request.after,
            prefix=prefix(request.stamp),
        )
        if request.stamp is not None and identity != request.stamp:
            raise CatalogRefused("CATALOG_STAMP_CHANGED", None, {"pointer": "/stamp"})
        if page["start"] is None:
            raise ItemRefused("ITEM_INVALID", "after")
        matches = []
        for hit in page["rows"]:
            row = Component(**hit["component"])
            matches.append(
                Match(
                    row.ref,
                    f"{row.title} — {row.purpose}"[: max(0, 298 - len(row.ref))],
                    hit["basis"],
                    row.hash,
                    row.definitions_hash,
                )
            )
        after = None
        if page["start"] + len(matches) < page["total"]:
            encoded = prefix(identity) + json.dumps(matches[-1].ref, ensure_ascii=False) + "]"
            after = sha256(encoded.encode()).hexdigest()
        return FindReply(identity, tuple(matches), page["total"], after)

    async def describe(self, call: CallContext, request: DescribeRequest) -> DescribeReply:
        if not 0 <= request.offset <= 2147483646:
            raise ItemRefused("ITEM_INVALID", "after")
        identity, page = await self._page(
            call, mode="describe", ref=request.ref, offset=request.offset
        )
        if page is None:
            raise CatalogRefused("ITEM_NOT_FOUND", None, {"ref": request.ref})
        if request.stamp != identity:
            raise CatalogRefused("CATALOG_STAMP_CHANGED", None, {"pointer": "/stamp"})
        if request.offset > page["length"]:
            raise ItemRefused("ITEM_INVALID", "after")
        return DescribeReply(
            identity,
            Component(**page["component"]),
            page["body"],
            page["length"] - request.offset - len(page["body"]),
        )
