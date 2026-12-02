"""Load the process's selected Provider table, and compare its rows to the seed catalog."""

from pathlib import Path

from mission_control.application.authoring.seed_catalog import SeedCatalog
from mission_control.domain.engine.compiler.manifest_types import Ref, split_ref
from mission_control.domain.search.provider_table import (
    ProviderTable,
    ProviderTableError,
    load_provider_table,
)

SHIPPED_PROVIDER_TABLE_DIR = (
    Path(__file__).resolve().parents[2] / "domain/search/provider_table_data"
)


def read_provider_table(directory: Path) -> ProviderTable:
    files = {
        p.relative_to(directory).as_posix(): p.read_bytes()
        for p in directory.rglob("*")
        if p.is_file()
    }
    return load_provider_table(files)


def check_provider_runnable(catalog: SeedCatalog, table: ProviderTable) -> None:
    """Check both directions, including every catalog version (R-06-85)."""
    refs = [Ref("provider:" + p.stem) for p in (catalog.directory / "provider").glob("*.yaml")]
    items = catalog.read_now(refs).items
    for ref, item in items.items():
        key, version = split_ref(ref)
        row = table.row(key)
        if row is None or row.pin != version or row.runnable != item.runnable:
            raise ProviderTableError("PROVIDER_TABLE_MISMATCH", str(ref), "runnable", "catalog")
    for key in table.providers():
        row = table.row(key)
        if row is not None and Ref(f"{key}@{row.pin}") not in items:
            raise ProviderTableError("PROVIDER_TABLE_MISMATCH", key, "pin", "catalog")
