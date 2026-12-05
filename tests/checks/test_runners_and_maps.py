"""Defect: a feature map or a runner of `./dev` says something the code does not do (MCB-16).

The feature map generator refuses a source that names what does not exist and follows the contract's
calls to the tables a function writes; `./dev evidence --check` finds an output whose bytes changed;
`./dev send` reads its inputs as the help says; and the operability bench does not fall below its
baseline, so a change to the documents or the tools that loses an answer shows as a number.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from tools.dev.feature_maps import FeatureMapError, find_tables, read_contract, render_map
from tools.dev.runs import check_evidence, read_inputs, sha256
from tools.search import bench_operability

ROOT = Path(__file__).resolve().parents[2]
REGISTRY = json.loads((ROOT / "releases" / "0.2.0" / "registry.json").read_text("utf-8"))["entries"]


def source(**part: object) -> dict[str, object]:
    whole = {
        "key": "p",
        "title": "P",
        "what": "w",
        "operations": [],
        "modules": [],
        "functions": [],
        "dev": [],
        **part,
    }
    return {"title": "T", "journey": "J", "part": [whole]}


@pytest.mark.parametrize(
    ("part", "refusal"),
    [
        ({"operations": ["launch_now"]}, "the operation launch_now is not in the registry"),
        ({"modules": ["Nowhere"]}, "the module 'Nowhere' is not in"),
        ({"functions": ["drop_everything"]}, "the contract function drop_everything does not"),
        ({"files": ["tools/dev/nowhere.py"]}, "the file tools/dev/nowhere.py does not exist"),
    ],
)
def test_a_map_of_what_is_gone_is_refused(part: dict[str, object], refusal: str) -> None:
    with pytest.raises(FeatureMapError, match=refusal):
        render_map(source(**part), REGISTRY, ROOT, "features/t.md")


def test_tables_follow_the_functions_a_function_calls() -> None:
    routines = read_contract(ROOT)
    # start_run writes run and unit itself, and launch_decision through internal/decide_launch.
    assert {"run", "unit", "launch_decision"} <= find_tables(routines, "start_run")
    assert find_tables(routines, "no_such_function") == set()


def test_a_map_row_is_generated_from_the_registry_and_the_code_map() -> None:
    text = render_map(
        source(operations=["approve"], functions=["record_approval"]), REGISTRY, ROOT, "x.md"
    )
    row = next(line for line in text.splitlines() if line.startswith("| 1 |"))
    assert "`approve`" in row and "Launch gate" in row and "approval" in row
    assert "`POST /v1/acts/approve`" in row  # approve is on the API only: no missionctl form
    assert "`tests/acceptance/test_04_launch.py`" in row
    assert "person (person only) · api:" in text


def test_a_field_takes_the_sources_example_where_a_name_would_mislead() -> None:
    fit = {"operations": ["fit"], "examples": {"stage": "/workflow/stages/scan"}}
    assert "`missionctl fit --stage /workflow/stages/scan MANIFEST`" in render_map(
        source(**fit), REGISTRY, ROOT, "x.md"
    )


def test_evidence_check_finds_an_output_whose_bytes_changed(tmp_path: Path) -> None:
    (tmp_path / "outputs" / "scan").mkdir(parents=True)
    (tmp_path / "outputs" / "scan" / "sdks.json").write_bytes(b'{"sdk_count": 0}')
    (tmp_path / "transcript.md").write_text("# Run transcript\n", encoding="utf-8")
    receipt = {
        "outputs": [
            {"file": "outputs/scan/sdks.json", "recorded_hash": sha256(b'{"sdk_count": 0}')}
        ]
    }
    (tmp_path / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
    assert check_evidence(tmp_path) == []
    (tmp_path / "outputs" / "scan" / "sdks.json").write_bytes(b'{"sdk_count": 1}')
    assert check_evidence(tmp_path) == [
        f"outputs/scan/sdks.json does not hash to {receipt['outputs'][0]['recorded_hash']}"
    ]


def test_send_reads_inputs_as_json_when_they_parse(tmp_path: Path) -> None:
    given = tmp_path / "inputs.json"
    given.write_text('{"topic": "from the file", "depth": 1}', encoding="utf-8")
    inputs = read_inputs(["topic=agent SDKs", 'scope={"deep": true}'], given)
    assert inputs == {"topic": "agent SDKs", "depth": 1, "scope": {"deep": True}}
    with pytest.raises(ValueError, match="NAME=VALUE"):
        read_inputs(["no-equals-sign"], None)


def test_the_operability_bench_holds_its_baseline() -> None:
    result = bench_operability.run(ROOT)
    baseline = json.loads(bench_operability.BASELINE.read_text(encoding="utf-8"))
    assert bench_operability.gate(result, baseline) == []
