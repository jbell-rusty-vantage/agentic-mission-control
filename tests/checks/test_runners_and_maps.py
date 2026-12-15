"""Defect: a feature map or a runner of `./dev` says something the code does not do (MCB-16).

The feature map generator refuses a source that names what does not exist, follows the contract's
calls to the tables a function writes, and gives an operation the route of its mode; the features
enforcer catches each form of a name that is gone and leaves untracked `.generated/` paths alone;
`./dev evidence --check` finds an output or a transcript whose bytes changed, and an output its
receipt does not list; `./dev send` reads its inputs as the help says and exits 2 on one it cannot;
`./dev watch` says why a unit waits; the mends of the blind pass hold; and the operability bench
does not fall below its baseline, so a change to the documents or the tools that loses an answer
shows as a number.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from tools.dev.feature_maps import (
    FeatureMapError,
    acceptance_file,
    find_tables,
    read_contract,
    read_modules,
    render_map,
    render_operation_index,
    render_part,
)
from tools.dev.planes import Registry
from tools.dev.registry_snapshot import render_snapshot
from tools.dev.runs import (
    Client,
    NotReady,
    Refused,
    check_evidence,
    main,
    read_inputs,
    read_waits,
    sha256,
)
from tools.search import bench_operability

ROOT = Path(__file__).resolve().parents[2]
# The registry the specs publish, as `./dev docs` writes it to .generated/registry.json.
REGISTRY = json.loads(render_snapshot())["entries"]
sys.path.append(str(ROOT / "tools" / "quality"))  # appended: see tools/quality/_launch.py
from _enforcer import enforcer_command  # noqa: E402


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


def test_a_specification_with_no_acceptance_file_is_refused() -> None:
    with pytest.raises(FeatureMapError, match="test_99_nothing.py of 99-nothing does not exist"):
        acceptance_file(ROOT, "99-nothing")


def test_tables_follow_the_functions_a_function_calls() -> None:
    routines = read_contract(ROOT)
    # start_run writes run and unit itself, and launch_decision through internal/decide_launch.
    assert {"run", "unit", "launch_decision"} <= find_tables(routines, "start_run")
    assert find_tables(routines, "no_such_function") == set()


def test_a_map_row_is_generated_from_the_registry_and_the_code_map() -> None:
    text = render_map(
        source(operations=["launch_approve"], functions=["record_approval"]), REGISTRY, ROOT, "x.md"
    )
    row = next(line for line in text.splitlines() if line.startswith("| 1 |"))
    assert "`launch_approve`" in row and "Launch gate" in row and "approval" in row
    assert "`POST /v1/acts/launch_approve`" in row  # on the API only: no missionctl form
    assert "`tests/acceptance/test_04_launch.py`" in row
    assert "person (person only) · api, page:" in text


def test_an_operation_off_the_cli_takes_the_route_of_its_mode() -> None:
    api_only = {**REGISTRY, "run_show": {**REGISTRY["run_show"], "surfaces": ["api"]}}
    text = render_map(source(operations=["run_show"]), api_only, ROOT, "x.md")
    assert "`POST /v1/reads/run_show`" in text and "/v1/acts/run_show" not in text


def test_a_field_takes_the_sources_example_where_a_name_would_mislead() -> None:
    fit = {"operations": ["workflow_fit"], "examples": {"stage": "/workflow/stages/scan"}}
    assert "`missionctl workflow fit --stage /workflow/stages/scan MANIFEST`" in render_map(
        source(**fit), REGISTRY, ROOT, "x.md"
    )


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("`missionctl workflow fit --nonsense 1 MANIFEST`", "features.operation"),  # no field
        ("`POST /v1/acts/launch_now`", "features.operation"),  # a route the registry lacks
        ("`missionctl put_secret --name X`", "features.operation"),  # an old one-word name
        ("`missionctl launch start now --run-id R`", "features.operation"),  # a stray word
        ("[the map](nowhere.md)", "features.path"),  # a link
        ("`docs/NOWHERE.md`", "features.path"),  # a file in capitals is a path, not a placeholder
        ("`deployments/local/.generated/local.env` and `.generated/runs/RUN_ID`", None),
        ("`./dev send f0.yaml` and `missionctl run show --run-id RUN_ID --json`", None),
        ("`missionctl run output body --run-id RUN_ID`", None),  # the longest words win
    ],
)
def test_the_features_enforcer_reads_every_form(
    tmp_path: Path, line: str, expected: str | None
) -> None:
    (tmp_path / "features").mkdir()
    (tmp_path / "features" / "map.md").write_text(f"# A map\n\n{line}\n", encoding="utf-8")
    done = subprocess.run(
        enforcer_command("features", "--root", str(tmp_path)),
        capture_output=True,
        text=True,
        check=False,
    )
    if expected is None:
        assert done.returncode == 0, done.stdout + done.stderr
    else:
        assert done.returncode == 1 and done.stdout.startswith(expected), done.stdout


def write_evidence(folder: Path) -> dict[str, object]:
    (folder / "outputs" / "scan").mkdir(parents=True)
    (folder / "outputs" / "scan" / "sdks.json").write_bytes(b'{"sdk_count": 0}')
    (folder / "transcript.md").write_text("# Run transcript\n", encoding="utf-8")
    receipt = {
        "outputs": [
            {"file": "outputs/scan/sdks.json", "recorded_hash": sha256(b'{"sdk_count": 0}')}
        ],
        "transcript_hash": sha256((folder / "transcript.md").read_bytes()),
    }
    (folder / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
    return receipt


def test_evidence_check_finds_an_output_whose_bytes_changed(tmp_path: Path) -> None:
    receipt = write_evidence(tmp_path)
    assert check_evidence(tmp_path) == []
    (tmp_path / "outputs" / "scan" / "sdks.json").write_bytes(b'{"sdk_count": 1}')
    hashed = receipt["outputs"][0]["recorded_hash"]  # type: ignore[index]
    assert check_evidence(tmp_path) == [f"outputs/scan/sdks.json does not hash to {hashed}"]


def test_evidence_check_finds_a_changed_transcript_an_unlisted_output_and_no_receipt(
    tmp_path: Path,
) -> None:
    write_evidence(tmp_path)
    (tmp_path / "transcript.md").write_text("# Another transcript\n", encoding="utf-8")
    (tmp_path / "outputs" / "scan" / "planted.json").write_bytes(b"{}")
    problems = check_evidence(tmp_path)
    assert any(p.startswith("transcript.md does not hash to") for p in problems)
    assert "outputs/scan/planted.json is not in the receipt" in problems
    (tmp_path / "receipt.json").write_text("{}", encoding="utf-8")
    assert check_evidence(tmp_path)[0].startswith("receipt.json cannot be read as a receipt")


def test_send_reads_inputs_as_json_when_they_parse(tmp_path: Path) -> None:
    given = tmp_path / "inputs.json"
    given.write_text('{"topic": "from the file", "depth": 1}', encoding="utf-8")
    inputs = read_inputs(["topic=agent SDKs", 'scope={"deep": true}'], given)
    assert inputs == {"topic": "agent SDKs", "depth": 1, "scope": {"deep": True}}


def test_send_exits_2_on_an_input_it_cannot_read(tmp_path: Path) -> None:
    manifest = str(tmp_path / "m.yaml")
    assert main(["send", manifest, "--input", "no-equals-sign"]) == 2
    (tmp_path / "list.json").write_text("[1]", encoding="utf-8")
    assert main(["send", manifest, "--inputs-file", str(tmp_path / "list.json")]) == 2


def test_watch_says_why_a_unit_waits() -> None:
    units = [
        {"address": "scan", "status": "waiting", "wait_reason": "person", "wait_detail": "fault",
         "reason": None},
        {"address": "summarize", "status": "accepted", "wait_reason": None, "wait_detail": None,
         "reason": None},
    ]  # fmt: skip

    class Fake:
        def read(self, operation: str, fields: dict[str, object]) -> dict[str, object]:
            assert operation == "run_units"
            return {"units": units, "page": {"next": None, "returned": 2, "more": False}}

    assert read_waits(Fake(), "run") == [  # type: ignore[arg-type]
        {"address": "scan", "status": "waiting", "wait_reason": "person", "wait_detail": "fault",
         "reason": None}
    ]  # fmt: skip


def test_the_mends_of_the_blind_pass_hold() -> None:
    planes = Registry(path=ROOT / "tools" / "dev" / "planes.toml", data={})
    assert planes.repo_root == ROOT  # the registry is two folders down, not one
    swept = subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            str(ROOT / "tools" / "dev" / "dev_cli.py"),
            "sweep",
            "--help",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert swept.returncode == 0 and "./dev sweep step-0" in swept.stdout


def test_the_operability_bench_holds_its_baseline() -> None:
    result = bench_operability.run(ROOT)
    baseline = json.loads(bench_operability.BASELINE.read_text(encoding="utf-8"))
    assert bench_operability.gate(result, baseline) == []


def test_a_part_whose_function_writes_a_table_with_no_file_is_refused() -> None:
    part = source(functions=["f"])["part"][0]  # type: ignore[index]
    with pytest.raises(FeatureMapError, match="the table ghost has no file in tables/"):
        render_part(1, part, REGISTRY, read_modules(ROOT), {"f": ({"ghost"}, set())}, ROOT)


def test_a_client_routes_by_mode_and_reads_a_lost_body_by_its_code() -> None:
    client = Client.__new__(Client)
    client.modes = {"run_entry": "read"}
    with pytest.raises(NotReady, match="launch_now is not in"):
        client.call("launch_now", {})  # a stale snapshot: never guessed as an act

    class Lost(Client):
        def call(self, operation, fields, document=None):  # type: ignore[no-untyped-def]
            raise Refused("run_entry refused: BODY_LOST", ("BODY_LOST",))

    assert Lost.__new__(Lost).read("run_entry", {}) == {"state": "lost"}


@pytest.mark.parametrize(
    "command",
    ["up", "restart", "down", "agent", "publisher", "send", "watch", "record", "evidence"],
)
def test_runner_help_needs_no_site_packages_or_uv(command: str) -> None:
    result = subprocess.run(
        [sys.executable, "-S", str(ROOT / "tools/dev/dev_cli.py"), command, "--help"],
        cwd=ROOT,
        env={"PATH": ""},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert f"./dev {command}" in result.stdout
    if command == "send":
        assert "still writes" in result.stdout


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"recorded_size": 2}, "has 16 bytes"),
        ({"file": "outputs/../transcript.md"}, "relative file"),
        ({"file": None}, "file name"),
        ({"recorded_hash": None}, "recorded_hash"),
    ],
)
def test_evidence_refuses_invalid_rows_without_contacting_the_stack(
    tmp_path: Path, change: dict[str, object], message: str
) -> None:
    receipt = write_evidence(tmp_path)
    receipt["outputs"][0].update(change)  # type: ignore[index]
    (tmp_path / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
    assert message in check_evidence(tmp_path)[0]
    assert main(["evidence", "--check", str(tmp_path)]) == 1


def test_every_registered_operation_has_one_implementation_route() -> None:
    index = render_operation_index(ROOT, REGISTRY)
    assert (ROOT / "features/operations.md").read_text(encoding="utf-8") == index
    for name in REGISTRY:
        matches = [line for line in index.splitlines() if line.startswith(f"| [`{name}`]")]
        assert len(matches) == 1
        assert ", ".join(sorted(REGISTRY[name]["surfaces"])) in matches[0]
    assert "person (person only) · api, page" in index
    with pytest.raises(FeatureMapError, match="without a domain: orphan"):
        render_operation_index(ROOT, {**REGISTRY, "orphan": {}})
