"""Defect: `fit` and a comparison draft disagree for a provider of the same table (03 §18.5)."""

from collections.abc import Iterator
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from shutil import copytree
from uuid import UUID

import pytest
import yaml
from tests.tables.compiler.file_catalog import SeedCatalog

from mission_control.application.authoring.fit import (
    FitLine,
    FitReply,
    FitRequest,
    _bounded,
    make_fit,
)
from mission_control.application.authoring.hook_routes import HookRoutes
from mission_control.application.authoring.provider_source import read_provider_table
from mission_control.application.authoring.world_reader import WorldReader
from mission_control.domain.engine.compiler import Compiler, release_registries
from mission_control.domain.engine.expressions import CelExpressionEvaluator
from mission_control.domain.sandbox.sandbox_configuration import use_installation_provider
from mission_control.domain.search.provider_checks import SessionCellCheck
from mission_control.domain.search.provider_table import ProviderTableReader
from mission_control.domain.surface.edge_types import Actor, CallContext, PrincipalId, TenantId
from mission_control.domain.surface.operation_registry import canonical_json
from mission_control.domain.surface.surface_generator import to_json


@pytest.fixture(autouse=True)
def _docker_installation() -> Iterator[None]:
    """These cases seal on an installation whose `MC_SANDBOX_PROVIDER` is `docker`; the default,
    Daytona, needs the tenant's key (the compiler case `sandbox_daytona_key_absent`)."""
    use_installation_provider("docker")
    yield
    use_installation_provider(None)


PROVIDERS = Path(__file__).parents[2] / "src/mission_control/domain/search/table_data"
SEED = Path(__file__).parents[1] / "tables/compiler/fixtures/seed_f0"
TENANT, OWNER = TenantId(UUID(int=1)), PrincipalId(UUID(int=2))
CALL = CallContext(
    TENANT, "local", OWNER, (Actor(OWNER, "person"),), {"grant": "owner"}, "fit", "api", None
)
POINTER = "/workflow/stages/scan"


def test_fit_keeps_the_longest_prefix_of_an_oversized_provider_table():
    lines = [FitLine(f"provider:test_provider_{i:02}@1", "not_runnable", (), ()) for i in range(30)]
    reply = _bounded(lines.copy(), "sha256:" + "a" * 64)
    assert len(canonical_json(to_json(reply)).decode()) <= 2000
    assert reply.omitted_lines == len(lines) - len(reply.lines) > 0
    assert reply.lines == tuple(lines[: len(reply.lines)])
    assert reply.trimmed == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("form", "placement", "level", "proof", "stability", "named"),
    [
        ("file", "file", "absent", "not_read", "ga", True),
        ("structured", "inline", "native", "documented", "ga", True),
        ("text", "reference", "emulated", "implemented", "beta", True),
        ("file", "reference", "native", "tested", "preview", True),
        ("structured", "file", "emulated", "integrated", "ga", True),
        ("text", "inline", "emulated", "qualified", "beta", True),
        ("text", "inline", "native", "qualified", "ga", False),
        ("text", "inline", "native", "qualified", "ga", "profile"),
    ],
)
async def test_fit_agrees_with_compile(tmp_path, form, placement, level, proof, stability, named):
    seed = copytree(SEED, tmp_path / "seed")
    table_dir = copytree(PROVIDERS, tmp_path / "table")
    source = table_dir / "providers/deep_agents.yaml"
    row = yaml.safe_load(source.read_bytes())
    # A file input with no promised media type can contain binary bytes. Both
    # providers admit this input so the comparison isolates the session cell.
    row["cells"]["receive_binary"].update(
        proof_state="qualified",
        suite="fit_table",
        run="evidence/fit_binary.json",
    )
    (table_dir / "evidence/fit_binary.json").write_text('{"pin":"0.7.43","fixture":"fit"}')
    alternative = deepcopy(row)
    alternative["provider"] = "provider:alternative"
    # Exercise both outcomes even when the installed provider qualifies reference reads.
    alternative["cells"]["open_reference"]["proof_state"] = "documented"
    (table_dir / "providers/alternative.yaml").write_text(yaml.safe_dump(alternative))
    (seed / "provider/alternative@0.7.43.yaml").write_text('ref: "provider:alternative@0.7.43"\n')
    row["cells"]["resume_session"].update(level=level, proof_state=proof, stability=stability)
    source.write_text(yaml.safe_dump(row))
    table = read_provider_table(table_dir)
    registries = release_registries()
    registries.register_check(
        SessionCellCheck("fit_table_check", "receive_binary", "receive binary data")
    )
    compiler = Compiler(registries, CelExpressionEvaluator())
    reader = WorldReader(compiler, SeedCatalog(seed), ProviderTableReader(table))
    reader.register_lookup("hooks_per_provider", HookRoutes(table))
    input_decl = {"name": "topic", "form": form, "max_bytes": 300}
    if form == "structured":
        input_decl["schema"] = "schema:sdk-list@1"
    stage = {
        "key": "scan",
        "kind": "agent",
        "instruction": "Summarize the input.",
        "inputs": [{"name": "topic", "from": "inputs.topic", "placement": placement}],
        "outputs": [{"name": "summary", "form": "text", "media_type": "text/plain"}],
    }
    if named == "profile":
        directory = seed / "harness_profile"
        directory.mkdir(exist_ok=True)
        for name in ("alternative", "deep_agents"):
            (directory / f"{name}@1.yaml").write_text(
                yaml.safe_dump(
                    {
                        "ref": f"harness_profile:{name}@1",
                        "body": {"settings": {"provider": f"provider:{name}@0.7.43"}},
                    }
                )
            )
        stage["harness_profile"] = "harness_profile:deep_agents@1"
    elif named:
        stage["environment"] = {"provider": "provider:deep_agents@latest"}
    workflow = {
        "key": "compare",
        "inputs": [input_decl],
        "environment": {"model": "model:default@1"},
        "transfer": {"profile": "transfer_profile:standard@1"},
        "stages": [stage],
    }
    manifest = {"manifest_version": 1, "workflow": workflow}
    data = yaml.safe_dump(manifest).encode()
    reply = await make_fit(reader, compiler, table)(CALL, FitRequest(data, POINTER))
    assert isinstance(reply, FitReply)
    assert tuple(line.provider for line in reply.lines) == (
        "provider:alternative@0.7.43",
        "provider:deep_agents@0.7.43",
    )
    world = await reader.for_draft(data, str(TENANT), str(OWNER), providers="all")
    original = compiler.compile(data, world, "draft").resolved.stages["scan"]
    complete = []
    trimmed = 0
    for line in reply.lines:
        if named == "profile":
            name = line.provider.partition(":")[2].partition("@")[0]
            stage["harness_profile"] = f"harness_profile:{name}@1"
        else:
            stage["environment"] = {"provider": line.provider}
        comparison = yaml.safe_dump(manifest).encode()
        changed = await reader.for_draft(comparison, str(TENANT), str(OWNER))
        result = compiler.compile(comparison, changed, "draft")
        assert line.outcome == ("refused" if result.refusals else "fits")
        judged = compiler.check_stage_cells(original, line.provider, world)
        assert judged.placements == result.resolved.stages["scan"].placements
        if placement == "reference":
            reference_refused = any(
                f.code == "CELL_NOT_QUALIFIED" and "open_reference" in f.why
                for f in result.refusals
            )
            assert reference_refused == (line.provider == "provider:alternative@0.7.43")
        for actual, expected in (
            (judged.refusals, result.refusals),
            (judged.warnings, result.warnings),
        ):
            assert [(f.code, f.reason, f.where) for f in actual] == [
                (f.code, f.reason, f.where) for f in expected
            ]
        full = replace(line, refusals=tuple(judged.refusals), warnings=tuple(judged.warnings))
        complete.append(full)
        if full != line:
            assert line.refusals == line.warnings == ()
            trimmed += 1
    # The two refused reference placements can exceed the API's presentation budget.
    assert reply.trimmed == trimmed
    assert len(canonical_json(to_json(reply)).decode()) <= 2000
    uncut = replace(reply, lines=tuple(complete), trimmed=0)
    assert (len(canonical_json(to_json(uncut)).decode()) > 2000) == bool(trimmed)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "flag", [{"admitted": False}, {"runnable": False}, {"granted": False}, {"state": "retired"}]
)
async def test_scoped_fit_excludes_ineligible_alternative(tmp_path, flag):
    seed = copytree(SEED, tmp_path / "seed")
    table_dir = copytree(PROVIDERS, tmp_path / "table")
    row = yaml.safe_load((table_dir / "providers/deep_agents.yaml").read_bytes())
    row["provider"] = "provider:alternative"
    (table_dir / "providers/alternative.yaml").write_text(yaml.safe_dump(row))
    ref = "provider:alternative@0.7.43"
    (seed / "provider/alternative@0.7.43.yaml").write_text(yaml.safe_dump({"ref": ref, **flag}))
    table = read_provider_table(table_dir)
    compiler = Compiler(release_registries(), CelExpressionEvaluator())
    reader = WorldReader(compiler, SeedCatalog(seed), ProviderTableReader(table))
    reader.register_lookup("hooks_per_provider", HookRoutes(table))
    data = (SEED.parent / "manifests/f0.yaml").read_bytes()
    call = replace(
        CALL, actor_chain=(Actor(PrincipalId(UUID(int=3)), "agent"),), authority={"grant": "scoped"}
    )
    reply = await make_fit(reader, compiler, table)(call, FitRequest(data, POINTER))
    assert isinstance(reply, FitReply)
    assert [line.provider for line in reply.lines] == ["provider:deep_agents@0.7.43"]
