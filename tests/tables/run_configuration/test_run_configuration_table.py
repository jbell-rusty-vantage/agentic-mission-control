"""04, A2. F0's graph and lock come from its seed catalog and a locked compile.

The case stores the expected bytes and hashes. Variants change one input to the seal.
"""

import json
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import pytest
import yaml

from mission_control.application.engine.session_activities import SessionActivities
from mission_control.application.ports.provider_port import ProviderRefused
from mission_control.domain.agents.agent_configuration import build_agent_config, standing_text
from mission_control.domain.engine.canonical_json import (
    Hash,
    decode_value,
    encode_value,
    hash_bytes,
    hash_canonical,
)
from mission_control.domain.engine.compiler.compile_types import CatalogItem, GraphIR, Lock
from mission_control.domain.engine.scheduler.state import RunId
from mission_control.domain.engine.sealed_plan import InputRef
from mission_control.domain.engine.session_wire import opening_state
from mission_control.domain.engine.unit_wire import SealedPlanRow, UnitRef, UnitStart
from mission_control.domain.launch.launch_types import LaunchSettings, WorkflowId
from mission_control.domain.launch.run_configuration import (
    build_configuration,
    canonical_bytes,
    check_inputs,
    decode_configuration,
    hash_of,
    input_bytes,
)
from mission_control.domain.sandbox.sandbox_configuration import use_installation_provider


@pytest.fixture(autouse=True)
def _docker_installation() -> Iterator[None]:
    """These cases seal on an installation whose `MC_SANDBOX_PROVIDER` is `docker`; the default,
    Daytona, needs the tenant's key (the compiler case `sandbox_daytona_key_absent`)."""
    use_installation_provider("docker")
    yield
    use_installation_provider(None)


@dataclass(frozen=True)
class SubmittedGraph:
    workflow_id: WorkflowId
    manifest_hash: Hash
    graph: GraphIR
    lock: Lock
    forecast_hash: Hash | None


def check_seal(case: dict[str, Any], group: str) -> None:
    data = json.loads((Path(__file__).with_name("fixtures") / "f0.json").read_bytes())
    for field, value in case["changes"].items():
        if field == "model":
            original = data["lock"]["entries"]["model:default@latest"]
            data["lock"]["entries"][value] = {**original, "written": value, "exact": value}
            data["lock"]["hash"] = hash_canonical(data["lock"]["entries"])
            graph = data["graph"]
            graph["stages"]["scan"]["environment"]["values"]["model"]["value"] = value
            graph["hash"] = hash_canonical({k: v for k, v in graph.items() if k != "hash"})
        else:
            data[field] = value
    submission = SubmittedGraph(
        WorkflowId(UUID(data["workflow_id"])),
        data["manifest_hash"],
        cast(GraphIR, decode_value(GraphIR, data["graph"])),
        cast(Lock, decode_value(Lock, data["lock"])),
        data["forecast_hash"],
    )
    items = {
        entry.exact: CatalogItem(
            entry.exact,
            entry.hash,
            "active",
            True,
            True,
            True,
            data["model"]["body"] if entry.exact.startswith("model:") else {},
        )
        for entry in submission.lock.entries.values()
    }
    checks = Path(__file__).parents[1] / "compiler/fixtures/seed_f0/check"
    for fixture in checks.glob("*.yaml"):
        doc = yaml.safe_load(fixture.read_bytes())
        if doc["ref"] in items:
            old = items[doc["ref"]]
            assert hash_canonical(doc) == old.hash
            items[doc["ref"]] = CatalogItem(
                old.ref, old.hash, "active", True, True, True, doc["body"]
            )
    hashes = {}
    for address, stage in submission.graph.stages.items():
        sealed = build_agent_config(stage, submission.lock, items)
        if group == "f0":
            assert canonical_bytes(sealed) == case["expect"]["stage_bytes"][address].encode()
        hashes[address] = hash_of(sealed)
    config = build_configuration(
        submission,
        RunId(UUID(data["run_id"])),
        data["compile_product_hash"],
        hashes,
        tuple(InputRef(**ref) for ref in data["inputs"]),
        data["date"],
        LaunchSettings(**data["settings"]),
    )
    if group == "f0":
        assert canonical_bytes(config) == case["expect"]["configuration_bytes"].encode()
        assert encode_value(config.hashes) == case["expect"]["hashes"]
    else:
        assert encode_value(config.hashes) == case["expect"]


CASES = Path(__file__).with_name("cases")


@pytest.mark.parametrize(
    "path", sorted(CASES.glob("*/*.json")), ids=lambda path: f"{path.parent.name}.{path.stem}"
)
def test_case(path: Path) -> None:
    case = json.loads(path.read_bytes())
    if path.parent.name == "decode":
        assert encode_value(decode_configuration(case["document"].encode())) == case["expect"]
    elif path.parent.name == "inputs":
        if "declared" in case:
            assert encode_value(check_inputs(case["declared"], case["given"])) == case["expect"]
        else:
            data, media = input_bytes(case["value"])
            assert [data.decode(), media] == case["expect"]
    else:
        check_seal(case, path.parent.name)


@pytest.mark.asyncio
async def test_historical_f0_seal_reopens_its_original_stage_blobs() -> None:
    original = json.loads((CASES / "decode/canonical_f0.json").read_bytes())
    run = decode_configuration(original["document"].encode())
    blobs = json.loads((CASES.parent / "fixtures/f0-stage-blobs.json").read_bytes())
    assert set(run.stable.stages) == set(blobs)
    for address, stage in run.stable.stages.items():
        data = blobs[address].encode()
        assert hash_bytes(data) == stage.configuration_hash
        assert json.loads(data)["model"]["ref"] == stage.model

        unit = UnitRef(uuid4(), "historical", run.per_run.run_id, address, 1)
        state = opening_state(UnitStart(unit, "agent", "plan", stage.configuration_hash, "", 0))
        custody = AsyncMock()
        custody.get.return_value = data
        units = AsyncMock()
        units.read_plan.return_value = SealedPlanRow({}, Hash("plan"), stage.configuration_hash, 0)
        worker = SessionActivities({}, units, Mock(), Mock(), custody, {})
        cfg = await worker.configuration(state)
        original_stage = json.loads(data)
        assert cfg.provider == original_stage["provider"]
        assert cfg.model.ref == stage.model and cfg.model.body == original_stage["model"]["body"]
        assert standing_text(cfg) == original_stage["instruction"]
        assert hash_canonical(cfg) == stage.configuration_hash
        assert [o.schema.document if o.schema else None for o in cfg.outputs] == [
            o["schema"]["body"] if o["schema"] else None for o in original_stage["outputs"]
        ]
        units.read_plan.return_value = SealedPlanRow(
            {}, Hash("plan"), hash_bytes(b"another stage"), 0
        )
        with pytest.raises(ProviderRefused) as refusal:
            await worker.configuration(state)
        assert (refusal.value.code, refusal.value.reason) == (
            "CONFIGURATION_CHANGED",
            "configuration",
        )
