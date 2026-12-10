"""The folder, projection, checks, startup and fit groups of 06 §18.5."""

import json
import sys
from dataclasses import fields, replace
from pathlib import Path
from shutil import copytree
from uuid import UUID

import pytest
import yaml
from tests.tables.compiler.file_catalog import SeedCatalog

from mission_control.application.edge.startup import settings_refusals
from mission_control.application.refusals import RefusalFactory
from mission_control.application.workflow.fit import StageFit
from mission_control.application.workflow.hook_routes import HookRoutes
from mission_control.application.workflow.provider_source import (
    SHIPPED_PROVIDER_TABLE_DIR,
    check_provider_runnable,
    read_provider_table,
)
from mission_control.application.workflow.workflow_surface import FitRequest
from mission_control.application.workflow.world_reader import WorldReader
from mission_control.bootstrap.process_settings import read_settings
from mission_control.bootstrap.provider_settings import configured_table
from mission_control.bootstrap.serving import RefusedToStart
from mission_control.domain.engine.compiler import Compiler, release_registries
from mission_control.domain.engine.compiler.manifest_types import Ref
from mission_control.domain.engine.expressions import CelExpressionEvaluator
from mission_control.domain.search.provider_checks import PROVIDER_MAPPER, SESSION_CELLS
from mission_control.domain.search.provider_table import ProviderTableError, ProviderTableReader
from mission_control.domain.surface.edge_types import (
    Actor,
    CallContext,
    PrincipalId,
    Refused,
    TenantId,
)

CASES = Path(__file__).parent / "cases"
FIXTURES = Path(__file__).parents[1] / "compiler/fixtures"


def cases(group):
    return [
        pytest.param(json.loads(path.read_bytes()), id=path.stem)
        for path in sorted((CASES / group).glob("*.json"))
    ]


@pytest.mark.parametrize("case", cases("folder"))
def test_folder(case, tmp_path):
    environment = {"MC_PRODUCTION": str(case["production"]).lower()}
    if case["directory"] is None:
        missing = [
            r for r in settings_refusals("api", environment) if "MC_PROVIDER_TABLE_DIR" in r.why
        ]
        assert [(r.code, r.reason) for r in missing] == [tuple(case["error"])]
        return
    folder = SHIPPED_PROVIDER_TABLE_DIR
    if case["directory"] == "copy":
        folder = copytree(folder, tmp_path / "copy")
    environment["MC_PROVIDER_TABLE_DIR"] = str(folder)
    settings = read_settings("api", environment)
    if "error" in case:
        with pytest.raises(RefusedToStart) as caught:
            configured_table("api", settings, release_registries())
        assert [(r.code, r.reason) for r in caught.value.refusals] == [tuple(case["error"])]
    else:
        assert configured_table("api", settings, release_registries()).version == case["version"]


@pytest.mark.asyncio
@pytest.mark.parametrize("case", cases("projection"))
async def test_projection(case):
    table = read_provider_table(SHIPPED_PROVIDER_TABLE_DIR)
    reader = ProviderTableReader(table)
    reply = await reader.read_cells(case["ask"])
    assert list(reply.cells) == case["cells"]
    assert reply.version == table.version
    assert tuple(await reader.list_providers()) == ("provider:deep_agents",)
    if case.get("absent"):
        assert reply.cells == {"provider:missing": None} and not reply.subsets
    if "pin" in case:
        key = case["ask"][0]
        projection, row = reply.cells[key], table.row(key)
        assert projection.provider == f"{key}@{case['pin']}"
        assert projection.pin == case["pin"]
        assert table.qualified(key) is case["qualified"]
        assert reply.subsets[key].keywords == row.schema_subset
        for cap in table.capabilities():
            cell = projection.cells[cap.key]
            stored = row.cells[cap.key]
            assert [f.name for f in fields(cell)] == case["fields"]
            assert cell.guarantee is (cap.klass == "guarantee")
            assert (cell.level, cell.proof_state, cell.stability, cell.enforcement, cell.limit) == (
                stored.level,
                stored.proof_state,
                stored.stability,
                stored.enforcement,
                stored.limit,
            )
        assert {k: projection.cells[k].guarantee for k in case["guarantee"]} == case["guarantee"]


@pytest.mark.asyncio
@pytest.mark.parametrize("case", cases("checks"))
async def test_registered_cell_checks(case, tmp_path):
    folder = copytree(SHIPPED_PROVIDER_TABLE_DIR, tmp_path / "table")
    file = folder / "providers/deep_agents.yaml"
    row = yaml.safe_load(file.read_bytes())
    row["cells"][case["cell"]].update(proof_state=case["proof"], level=case["level"])
    file.write_text(yaml.safe_dump(row))
    reader = ProviderTableReader(read_provider_table(folder))
    compiler = Compiler(release_registries(), CelExpressionEvaluator())
    data = (FIXTURES / "manifests/f0.yaml").read_bytes()
    world_reader = WorldReader(compiler, SeedCatalog(FIXTURES / "seed_f0"), reader)
    world_reader.register_lookup("hooks_per_provider", HookRoutes(reader.table))
    world = await world_reader.for_draft(
        data, "00000000-0000-0000-0000-000000000001", "00000000-0000-0000-0000-000000000002"
    )
    stage = compiler.compile(data, world, "draft").resolved.stages["scan"]
    check = {c.name: c for c in (PROVIDER_MAPPER, SESSION_CELLS)}[case["check"]]
    findings = check.run(
        replace(stage, opens_session=case["opens"]),
        world.provider_table.cells["provider:deep_agents"],
        stage.where,
        world,
    )
    assert [f.code for f in findings] == ([case["error"]] if case["error"] else [])
    if findings:
        assert case["need"] in findings[0].what


@pytest.mark.parametrize("case", cases("startup"))
def test_provider_runnable(case, tmp_path):
    directory = copytree(FIXTURES / "seed_f0", tmp_path / "seed")
    file = directory / "provider/deep_agents@0.7.43.yaml"
    mutation = case["mutation"]
    if mutation == "runnable":
        file.write_text(file.read_text() + "\nrunnable: false\n")
    elif mutation == "missing_item":
        file.unlink()
    elif mutation is not None:
        ref = "deep_agents@0.7.44" if mutation == "unexpected_pin" else "extra@1"
        file.with_name(ref + ".yaml").write_text(f'ref: "provider:{ref}"\n')
    catalog, table = SeedCatalog(directory), read_provider_table(SHIPPED_PROVIDER_TABLE_DIR)
    refs = [Ref(f"provider:{path.stem}") for path in file.parent.glob("*.yaml")]
    providers = tuple(catalog.read_now(refs).items.values())
    if case["error"] is None:
        check_provider_runnable(providers, table)
    else:
        with pytest.raises(ProviderTableError) as caught:
            check_provider_runnable(providers, table)
        assert caught.value.code == case["error"]


@pytest.mark.asyncio
@pytest.mark.parametrize("case", cases("fit"))
async def test_fit_non_runnable(case, tmp_path):
    folder = copytree(SHIPPED_PROVIDER_TABLE_DIR, tmp_path / "table")
    seed = copytree(FIXTURES / "seed_f0", tmp_path / "seed")
    row = yaml.safe_load((folder / "providers/deep_agents.yaml").read_bytes())
    row.update(provider=case["add"], runnable=case["runnable"])
    key = case["add"].removeprefix("provider:")
    (folder / f"providers/{key}.yaml").write_text(yaml.safe_dump(row))
    (seed / f"provider/{key}@{row['pin']}.yaml").write_text(
        yaml.safe_dump({"ref": f"{case['add']}@{row['pin']}", "runnable": case["runnable"]})
    )
    table = read_provider_table(folder)
    compiler = Compiler(release_registries(), CelExpressionEvaluator())
    reader = WorldReader(compiler, SeedCatalog(seed), ProviderTableReader(table))
    reader.register_lookup("hooks_per_provider", HookRoutes(table))
    owner = PrincipalId(UUID(int=2))
    call = CallContext(
        TenantId(UUID(int=1)),
        "local",
        owner,
        (Actor(owner, "person"),),
        {"grant": "owner"},
        "fit",
        "api",
        None,
    )
    request = FitRequest((FIXTURES / "manifests/f0.yaml").read_bytes(), "/workflow/stages/scan")
    judged = []

    def trace(frame, event, _):
        if event == "call" and frame.f_code is Compiler.check_stage_cells.__code__:
            judged.append(frame.f_locals["provider"])

    fit = StageFit(
        world=reader,
        compiler=compiler,
        table=table,
        refusals=RefusalFactory(compiler.registries),
    )
    previous = sys.getprofile()
    try:
        sys.setprofile(trace)
        reply = await fit.fit(call, request.manifest, request.stage, request.stamp)
    finally:
        sys.setprofile(previous)
    assert [[line.provider, line.outcome] for line in reply.lines] == case["expected"]
    assert not reply.lines[-1].refusals and not reply.lines[-1].warnings
    assert judged == case["judged"]
    assert await fit.fit(call, request.manifest, request.stage, reply.stamp) == reply
    with pytest.raises(Refused) as caught:
        await fit.fit(call, request.manifest, request.stage, "previous-catalog-generation")
    refused = caught.value.refusals[0]
    assert refused.code == "CATALOG_STAMP_CHANGED"
    assert "exact selected refs" in refused.remedy.text
