"""Load validated, shipped catalog versions at API startup (08, A1–A3)."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from mission_control.application.ports.catalog_port import (
    CatalogPort,
    CatalogRefused,
)
from mission_control.domain.catalog.catalog_items import (
    ItemFile,
    ItemRefused,
    parse_ref,
    read_item_file,
)
from mission_control.domain.catalog.item_bodies import validate_body
from mission_control.domain.engine.compiler.manifest_types import Ref
from mission_control.domain.surface.edge_types import PrincipalId, TenantId

SHIPPED_SEED_DIR = Path(__file__).resolve().parents[1] / "authoring" / "seed_items"


class ShippedInvalid(Exception):
    """A seed file could not be loaded for the given reason."""

    def __init__(self, path: str, reason: str) -> None:
        super().__init__(path, reason)
        self.path = path
        self.reason = reason


@dataclass(frozen=True)
class ShippedLoad:
    """Counts and catalog generation after loading the effective seed files."""

    files: int
    created: int
    generation: str


class SeedLoader:
    """Load shipped versions once at API startup through CatalogPort (08 A1–A3)."""

    def __init__(self, port: CatalogPort, production: bool, tenant_owner: PrincipalId) -> None:
        self.port = port
        self.production = production
        self.tenant_owner = tenant_owner

    async def load(self, tenant: TenantId, directories: Sequence[Path]) -> ShippedLoad:
        """Validate all directories, then write each effective version.

        Args:
            tenant: Tenant receiving the shipped versions.
            directories: Seed roots in order. Later roots override earlier refs.

        Returns:
            File and creation counts and the resulting catalog generation.

        Raises:
            ShippedInvalid: A path, document, definition or existing version conflicts.
        """
        effective: dict[Ref, tuple[str, ItemFile]] = {}
        for directory in directories:
            effective.update(self._read_seed_files(directory))
        return await self._put_seed_items(tenant, effective)

    def _read_seed_files(self, directory: Path) -> dict[Ref, tuple[str, ItemFile]]:
        effective: dict[Ref, tuple[str, ItemFile]] = {}
        if not directory.is_dir():
            raise ShippedInvalid(str(directory), "path")
        paths = sorted(
            (path for path in directory.rglob("*") if path.is_file()),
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
                if self.production and file.kind == "model" and file.body.get("kind") == "scripted":
                    continue
                validate_body(file, self.production)
            except ItemRefused as error:
                raise ShippedInvalid(relative, error.reason) from error
            effective[file.ref] = relative, file
        return effective

    async def _put_seed_items(
        self, tenant: TenantId, effective: dict[Ref, tuple[str, ItemFile]]
    ) -> ShippedLoad:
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
            generation = (await self.port.read(tenant, self.tenant_owner, [])).generation
        return ShippedLoad(len(effective), created, generation)
