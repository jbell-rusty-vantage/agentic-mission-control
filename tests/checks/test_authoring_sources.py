"""Defect: provider startup or the World reader's inputs used by prepare_submission are not
immutable (03 A9, 06 A6)."""

from collections.abc import Iterator
from pathlib import Path
from shutil import copytree

import pytest
from tests.tables.compiler.file_catalog import SeedCatalog

from mission_control.application.authoring.hook_routes import HookRoutes
from mission_control.application.authoring.provider_source import (
    read_provider_table,
)
from mission_control.application.authoring.world_reader import WorldReader
from mission_control.domain.engine.compiler import Compiler, release_registries
from mission_control.domain.engine.compiler.authoring_requests import (
    ValidateRequest,
    validate_manifest,
)
from mission_control.domain.engine.compiler.findings import write_detail
from mission_control.domain.engine.expressions import CelExpressionEvaluator
from mission_control.domain.sandbox.sandbox_configuration import use_installation_provider
from mission_control.domain.search.provider_table import ProviderTableReader


@pytest.fixture(autouse=True)
def _docker_installation() -> Iterator[None]:
    """These cases seal on an installation whose `MC_SANDBOX_PROVIDER` is `docker`; the default,
    Daytona, needs the tenant's key (the compiler case `sandbox_daytona_key_absent`)."""
    use_installation_provider("docker")
    yield
    use_installation_provider(None)


TESTS = Path(__file__).parents[1]
FILES = TESTS / "tables/compiler/fixtures"
PROVIDERS = TESTS.parent / "src/mission_control/domain/search/table_data"


@pytest.mark.asyncio
async def test_world_for_lock_reads_current_names_and_exact_bodies(tmp_path):
    seed = copytree(FILES / "seed_f0", tmp_path / "seed")
    compiler = Compiler(release_registries(), CelExpressionEvaluator())
    providers = ProviderTableReader(read_provider_table(PROVIDERS))
    absent = await providers.read_cells(["provider:unknown"])
    assert absent.cells == {"provider:unknown": None} and not absent.subsets
    reader = WorldReader(compiler, SeedCatalog(seed), providers)
    reader.register_lookup("hooks_per_provider", HookRoutes(providers.table))
    data = (FILES / "manifests/f0.yaml").read_bytes()
    world = await reader.for_draft(
        data, "00000000-0000-0000-0000-000000000001", "00000000-0000-0000-0000-000000000002"
    )
    lock = compiler.compile(data, world, "draft").lock
    assert lock is not None
    (seed / "model/default@2.yaml").write_text('ref: "model:default@2"\n')
    pinned = await reader.for_lock(data, lock, world.tenant, world.owner)
    assert pinned.catalog is None and pinned.lock == lock
    assert pinned.current.resolved["model:default@latest"] == "model:default@2"
    assert all(pinned.items[e.hash].ref == e.exact for e in lock.entries.values())


@pytest.mark.parametrize(
    ("before", "after", "pointer"),
    [
        (
            b"from: scan.sdks",
            b"from: scan." + b"missing" * 1400,
            "/workflow/stages/summarize/inputs/sdks/from",
        ),
        (b"key: sdk-scan", b"key: sdk-scan\n  fail_fast: " + b"x" * 9200, "/workflow/fail_fast"),
    ],
)
def test_diagnostics_excerpt_large_user_values_before_the_first_check_reply(before, after, pointer):
    data = (FILES / "manifests/f0.yaml").read_bytes().replace(before, after)
    finding = validate_manifest(ValidateRequest(data)).refusals[0]
    assert finding.where == pointer and "characters" in finding.what
    assert len(write_detail(finding)) < 1200
