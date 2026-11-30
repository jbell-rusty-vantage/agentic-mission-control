"""`SeedCatalog`: the stand-in for 08's Catalog reads at build step 2 (03, section 2, "The seed
catalog"; FV-D174). It implements `CatalogReads` over a directory of item files, one YAML file for
each version of an item at `<kind>/<id>@<version>.yaml`, and reads the directory at every call, so
its answer follows the files. 08 takes it over at build step 3.

Rules (section 2): 1. an item's hash is the hash of the canonical JSON of `{"body", "ref"}`;
2. the generation is the hash of the sorted list of each item's `[ref, hash, state, admitted,
runnable, granted]`; 3. `@latest` resolves to the highest version that is active and admitted, or
else the highest; 4. every ref asked is a key of `resolved`, and `granted` is the file's; 5.
`tool_definitions` and `footprint` are none; 6. an item file is read by the manifest's rules, and a
bad file fails the read, naming it.

The directory is given by the caller. `SHIPPED_SEED_DIR` names the directory that ships; reading
`MC_SEED_DIR` against it is the World reader's, which is not built yet (nothing reads it here).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path
from typing import get_args

from mission_control.domain.engine.canonical_json import hash_canonical
from mission_control.domain.engine.compiler.base_schema import REF_PATTERN
from mission_control.domain.engine.compiler.compile_types import (
    CatalogItem,
    CatalogSlice,
    ItemState,
    PrincipalId,
    TenantId,
)
from mission_control.domain.engine.compiler.manifest_types import Ref, split_ref
from mission_control.domain.engine.compiler.yaml_document import ParsedDocument, read_document

ITEM_KEYS = frozenset({"ref", "state", "admitted", "runnable", "granted", "body"})
STATES: tuple[ItemState, ...] = get_args(ItemState)
_REF = re.compile(REF_PATTERN)
# The seed directory that ships with Mission Control (section 2, "What ships"): what `MC_SEED_DIR`
# names in an installation, read by the bootstrap (01, 7.8).
SHIPPED_SEED_DIR = Path(__file__).resolve().parent / "seed_items"


class CatalogReadError(Exception):
    """The seed directory cannot be read: a file whose path, form or `ref` breaks rule 6. The
    World reader returns it as `WORLD_UNAVAILABLE`, `catalog`."""


def order_version(version: str) -> tuple[tuple[int, int | str], ...]:
    """Rule 3's order of versions: part by part at each `.`, a part of digits as a number and before
    any text, other parts as text by code point; a shorter version whose parts all equal the
    longer's comes first."""
    return tuple((0, int(p)) if p.isdigit() else (1, p) for p in version.split("."))


class SeedCatalog:
    """`CatalogReads` over one seed directory."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory

    async def read_items(
        self, tenant: TenantId, owner: PrincipalId, refs: Sequence[Ref]
    ) -> CatalogSlice:
        return self.read_now(refs)

    def read_now(self, refs: Sequence[Ref]) -> CatalogSlice:
        """The slice for `refs`, read from the directory now."""
        items = self._read_all()
        generation = hash_canonical(
            sorted(
                [item.ref, item.hash, item.state, item.admitted, item.runnable, item.granted]
                for item in items.values()
            )
        )
        resolved: dict[Ref, Ref | None] = {}
        named: dict[Ref, CatalogItem] = {}
        for ref in refs:
            exact = self._resolve(ref, items)
            resolved[ref] = exact
            if exact is not None:
                named[exact] = items[exact]
        return CatalogSlice(str(generation), resolved, named)

    @staticmethod
    def _resolve(ref: Ref, items: dict[Ref, CatalogItem]) -> Ref | None:
        if _REF.match(ref) is None:
            return None
        name, version = split_ref(ref)
        if version != "latest":
            return ref if ref in items else None
        prefix = f"{name}@"
        versions = [r for r in items if r.startswith(prefix)]
        usable = [r for r in versions if items[r].state == "active" and items[r].admitted]
        pool = usable or versions
        if not pool:
            return None
        return max(pool, key=lambda r: order_version(r.removeprefix(prefix)))

    def _read_all(self) -> dict[Ref, CatalogItem]:
        if not self.directory.is_dir():
            raise CatalogReadError(f"{self.directory}: the seed directory does not exist")
        items: dict[Ref, CatalogItem] = {}
        for file in sorted(p for p in self.directory.rglob("*") if p.is_file()):
            relative = file.relative_to(self.directory).as_posix()
            item = self._read_file(file, relative)
            items[item.ref] = item
        return items

    @staticmethod
    def _read_file(file: Path, relative: str) -> CatalogItem:
        kind, _, stem = relative.removesuffix(".yaml").partition("/")
        if (
            not relative.endswith(".yaml")
            or not _REF.match(f"{kind}:{stem}")
            or stem.endswith("@latest")
        ):
            raise CatalogReadError(f"{relative}: not a path `<kind>/<id>@<version>.yaml`")
        parsed = read_document(file.read_bytes())
        if not isinstance(parsed, ParsedDocument):
            raise CatalogReadError(f"{relative}: {parsed.what}")
        value = parsed.value
        extra = sorted(set(value) - ITEM_KEYS)
        if extra:
            raise CatalogReadError(f"{relative}: it holds the key {', '.join(extra)}")
        ref = value.get("ref")
        if ref != f"{kind}:{stem}":
            raise CatalogReadError(f"{relative}: its ref {ref!r} is not its path")
        state = value.get("state", "active")
        if state not in STATES:
            raise CatalogReadError(
                f"{relative}: its state {state!r} is not one of {', '.join(STATES)}"
            )
        flags = {}
        for key in ("admitted", "runnable", "granted"):
            flag = value.get(key, True)
            if not isinstance(flag, bool):
                raise CatalogReadError(f"{relative}: its {key} is not true or false")
            flags[key] = flag
        body = value.get("body", {})
        if body is None:
            body = {}
        if not isinstance(body, dict):
            raise CatalogReadError(f"{relative}: its body is not a mapping")
        return CatalogItem(
            ref=Ref(ref),
            hash=hash_canonical({"body": body, "ref": ref}),
            state=state,
            admitted=flags["admitted"],
            runnable=flags["runnable"],
            granted=flags["granted"],
            body=body,
        )
