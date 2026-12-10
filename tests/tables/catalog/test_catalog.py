"""A catalog startup validates the whole seed before it writes an item."""

import asyncio
import json
from pathlib import Path
from typing import cast
from uuid import UUID

import pytest

from mission_control.application.catalog.items import CatalogDefect, ItemStore
from mission_control.application.catalog.seed import SeedLoader, ShippedInvalid
from mission_control.application.ports.catalog_port import (
    ActBy,
    CatalogPort,
    CatalogRead,
    CatalogRefused,
    PutResult,
)
from mission_control.application.ports.remote_server_port import RemoteServerProbe
from mission_control.domain.catalog.catalog_items import ItemFile
from mission_control.domain.surface.edge_types import PrincipalId, TenantId


class LoadPort:
    def __init__(self, refuse: bool) -> None:
        self.refuse = refuse
        self.writes: list[list[object]] = []

    async def read(self, tenant: TenantId, owner: PrincipalId, refs: list[str]) -> CatalogRead:
        assert not refs
        return CatalogRead("0", {}, {})

    async def put(
        self,
        tenant: TenantId,
        item: ItemFile,
        admitted: bool,
        by: ActBy | None,
        replace: bool = False,
    ) -> PutResult:
        assert admitted and by is None
        self.writes.append([item.ref, item.body, replace])
        if self.refuse:
            raise CatalogRefused("ITEM_VERSION_EXISTS", None, {"ref": item.ref})
        return PutResult(item.ref, item.hash, "1", True)


@pytest.mark.parametrize(
    "path", sorted(Path(__file__).with_name("cases").glob("*.yaml")), ids=lambda p: p.stem
)
def test_load(path: Path, tmp_path: Path) -> None:
    case = json.loads(path.read_text())
    directories = []
    for index, directory in enumerate(case["dirs"]):
        folder = tmp_path / str(index)
        directories.append(folder)
        for relative, document in directory.items():
            dest = folder / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(json.dumps(document))
    port = LoadPort(case.get("refuse", False))
    catalog = SeedLoader(
        cast(CatalogPort, port),
        case["production"],
        PrincipalId(UUID(int=1)),
    )
    tenant = TenantId(UUID(int=2))
    if case.get("reason"):
        with pytest.raises(ShippedInvalid) as error:
            asyncio.run(catalog.load(tenant, directories))
        assert (error.value.path, error.value.reason) == (case["bad"], case["reason"])
    else:
        result = asyncio.run(catalog.load(tenant, directories))
        assert result.files == result.created == len(case["writes"])
    assert port.writes == case["writes"]


@pytest.mark.asyncio
@pytest.mark.parametrize("last_generation", ["1", "2"])
async def test_startup_reads_large_kinds_within_sql_bound(last_generation):
    from mission_control.application.ports.catalog_port import ItemRow, StoredItem
    from mission_control.domain.catalog.catalog_items import MAX_REFS, version_key
    from mission_control.domain.engine.canonical_json import hash_bytes
    from mission_control.domain.engine.compiler.manifest_types import Ref

    refs = [Ref(f"provider:large@{n}") for n in range(MAX_REFS + 1)]

    class LargeKindPort:
        def __init__(self):
            self.batches = []

        async def list_rows(self, tenant, kind, state, after, limit, principal):
            start = (
                refs.index(Ref(f"provider:large@{int(after.version_key[4:])}")) + 1 if after else 0
            )
            return [
                ItemRow(ref, version_key(ref.split("@")[1]), "active", True, True, False, None)
                for ref in refs[start : start + limit]
            ]

        async def read(self, tenant, owner, asked):
            self.batches.append(list(asked))
            items = {}
            for ref in asked:
                document = json.dumps({"ref": ref, "body": {"name": "large"}}).encode()
                items[ref] = StoredItem(
                    ref,
                    hash_bytes(document),
                    "active",
                    True,
                    True,
                    True,
                    document,
                    None,
                    None,
                    None,
                    None,
                )
            generation = "1" if len(self.batches) == 1 else last_generation
            return CatalogRead(generation, {ref: ref for ref in asked}, items)

    port = LargeKindPort()
    owner = PrincipalId(UUID(int=1))
    catalog = ItemStore(cast(CatalogPort, port), cast(RemoteServerProbe, None), False, owner)
    tenant = TenantId(UUID(int=2))
    if last_generation == "1":
        items = await catalog.all_of_kind(tenant, owner, "provider")
        assert [item.ref for item in items] == refs
    else:
        with pytest.raises(CatalogDefect, match="catalog changed"):
            await catalog.all_of_kind(tenant, owner, "provider")
    assert port.batches == [refs[:MAX_REFS], refs[MAX_REFS:]]
