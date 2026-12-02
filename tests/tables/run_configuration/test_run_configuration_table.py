"""04, A2. F0's graph and lock come from its seed catalog and a locked compile.

The case stores the expected bytes and hashes. Variants change one input to the seal.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast
from uuid import UUID

import pytest

from mission_control.domain.engine.canonical_json import (
    Hash,
    decode_value,
    encode_value,
    hash_canonical,
)
from mission_control.domain.engine.compiler.compile_types import GraphIR, Lock
from mission_control.domain.engine.scheduler.state import RunId
from mission_control.domain.engine.sealed_plan import InputRef
from mission_control.domain.launch.launch_types import LaunchSettings, WorkflowId
from mission_control.domain.launch.run_configuration import (
    build_configuration,
    canonical_bytes,
    check_inputs,
    decode_configuration,
    hash_of,
    input_bytes,
    stand_in_for,
)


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
    hashes = {}
    for address, stage in submission.graph.stages.items():
        sealed = stand_in_for(stage, data["model"]["body"])
        if group == "f0":
            assert canonical_bytes(sealed) == case["expect"]["stand_in_bytes"][address].encode()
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
