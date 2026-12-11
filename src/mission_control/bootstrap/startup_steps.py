"""Run API startup policy, catalog loading and provider checks before serving requests."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from pathlib import Path

from mission_control.application.catalog.items import ItemStore
from mission_control.application.catalog.seed import SHIPPED_SEED_DIR, SeedLoader, ShippedInvalid
from mission_control.application.edge.startup import STARTUP_LOG, NamedCheck
from mission_control.application.refusals import operation_refusal
from mission_control.application.workflow.provider_source import check_provider_runnable
from mission_control.bootstrap.provider_settings import (
    provider_start_refusal,
    scripted_model_refusal,
)
from mission_control.bootstrap.services import Services
from mission_control.domain.engine.compiler import CompilerRegistries
from mission_control.domain.engine.compiler.yaml_document import ParsedDocument, read_document
from mission_control.domain.search.provider_table import (
    ProviderTable,
    ProviderTableError,
)
from mission_control.domain.surface.edge_types import (
    PrincipalId,
    Refusal,
    TenantId,
)


def _has_scripted_model(directory: Path) -> bool:
    """Preserve the production scripted-model refusal ahead of the general seed refusal."""
    for path in sorted((directory / "model").glob("*.yaml")):
        try:
            document = read_document(path.read_bytes())
        except OSError:
            continue
        if isinstance(document, ParsedDocument):
            body = document.value.get("body")
            if isinstance(body, dict) and body.get("kind") == "scripted":
                return True
    return False


@dataclass(frozen=True, kw_only=True)
class RefuseScriptedModelInProduction:
    """Check the development seed for scripted models before any items are loaded.

    Used by: startup_steps. Calls: the seed file reader and scripted_model_refusal.
    """

    production: bool
    development_seed: Path | None
    registries: CompilerRegistries

    async def run(self) -> Refusal | None:
        """Return the production refusal when the seed contains a scripted model."""
        if self.production and self.development_seed is not None:
            if await asyncio.to_thread(_has_scripted_model, self.development_seed):
                return scripted_model_refusal("api", self.registries)
        return None


@dataclass(frozen=True, kw_only=True)
class LoadCatalogSeed:
    """Write the shipped seed and any development seed to the installation catalog.

    Used by: startup_steps. Calls: SeedLoader.load. Invalid items refuse startup.
    """

    production: bool
    development_seed: Path | None
    seed: SeedLoader
    tenant: TenantId
    registries: CompilerRegistries

    async def run(self) -> Refusal | None:
        """Load the seed directories in order and report the first loading failure."""
        directories = [SHIPPED_SEED_DIR]
        try:
            if self.development_seed is not None:
                if self.production:
                    raise ShippedInvalid(str(self.development_seed), "seed_in_production")
                directories.append(self.development_seed)
            await self.seed.load(self.tenant, directories)
        except ShippedInvalid as error:
            path, reason = str(error.path), error.reason
        except Exception:
            STARTUP_LOG.exception("Loading the catalog into PostgreSQL failed")
            path, reason = "", "database"
        else:
            return None
        refusal = operation_refusal(self.registries, "CATALOG_SEED_INVALID", reason, path)
        return replace(refusal, what=f"The item file {path!r} cannot be loaded: {reason}.")


@dataclass(frozen=True, kw_only=True)
class RequireRunnableProvider:
    """Check that the installed providers can run with the configured provider table.

    Used by: startup_steps. Calls: ItemStore.all_of_kind and check_provider_runnable.
    """

    items: ItemStore
    tenant: TenantId
    owner: PrincipalId
    table: ProviderTable
    registries: CompilerRegistries

    async def run(self) -> Refusal | None:
        """Report the refusal from the provider table when the catalog cannot run."""
        try:
            providers = await self.items.all_of_kind(self.tenant, self.owner, "provider")
            check_provider_runnable(providers, self.table)
        except ProviderTableError as error:
            return provider_start_refusal(self.registries, error).refusals[0]
        return None


def startup_steps(services: Services) -> tuple[NamedCheck, ...]:
    """List post-database startup steps in execution order, including their dependencies."""
    registries = services.compiler.registries
    installation = services.installation
    scripted = RefuseScriptedModelInProduction(
        production=services.settings.production,
        development_seed=services.development_seed,
        registries=registries,
    )
    load = LoadCatalogSeed(
        production=services.settings.production,
        development_seed=services.development_seed,
        registries=registries,
        seed=services.seed,
        tenant=installation.tenant_id,
    )
    provider = RequireRunnableProvider(
        registries=registries,
        items=services.items,
        tenant=installation.tenant_id,
        owner=installation.owner_principal,
        table=services.provider_table,
    )
    return (
        services.object_storage_check,
        NamedCheck("scripted_model", scripted.run),
        NamedCheck("catalog_seed", load.run, requires_prior_success=True),
        NamedCheck("provider_runnable", provider.run, requires_prior_success=True),
    )
