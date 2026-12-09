"""Defect: `./dev gate` runs with no gate issue, or with a `Refs:` that is no id, so its release
commit is refused by `commits.trailers` at line 5 after the gate has cut the release (02, A10:
"the gate's commits name it"; 9.6).

These checks exercise the arguments, candidate and proof contracts without starting a stack.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tomllib
from copy import deepcopy
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "dev"))

import dev_gate  # noqa: E402 (tools/dev is not a package)
import f1_evidence  # noqa: E402


def test_release_candidate_rejects_uncommitted_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def git(*args: str) -> str:
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()

    git("init", "--quiet")
    git(
        "-c",
        "user.name=Gate",
        "-c",
        "user.email=gate@example.invalid",
        "commit",
        "--allow-empty",
        "-m",
        "base",
    )
    monkeypatch.setattr(dev_gate, "ROOT", tmp_path)
    gate = dev_gate.Gate(1, "MCB-7", head=git("rev-parse", "HEAD"))
    assert not dev_gate.candidate_changes(gate)
    rulings = tmp_path / dev_gate.RULINGS
    rulings.parent.mkdir(parents=True)
    rulings.write_text("# Review findings\n")
    assert not dev_gate.candidate_changes(gate)
    (tmp_path / "changed.py").write_text("value = 3\n")
    assert dev_gate.candidate_changes(gate) == ["changed outside gate evidence: changed.py"]
    git("add", "changed.py")
    assert dev_gate.candidate_changes(gate) == ["changed outside gate evidence: changed.py"]
    git("-c", "user.name=Gate", "-c", "user.email=gate@example.invalid", "commit", "-m", "edit")
    assert dev_gate.candidate_changes(gate) == ["HEAD changed during the gate"]


def test_step_one_requires_all_31_passes_at_head(tmp_path: Path, monkeypatch) -> None:
    for key, count in {
        "00-canon-and-provenance": 4,
        "01-architecture": 14,
        "02-code-organization-and-build-protocol": 13,
        "03-manifest-and-compiler": 19,
        "04-launch": 12,
        "05-engine": 12,
        "06-provider-port-and-deep-agents-adapter": 9,
        "07-record": 11,
    }.items():
        criteria = [{"id": f"AC-{i}", "outcome": "pass"} for i in range(1, count + 1)]
        if key == "03-manifest-and-compiler":
            criteria[15]["outcome"] = "not_built"
        path = tmp_path / f"{key}.json"
        path.write_text(json.dumps({"key": key, "commit": "head", "criteria": criteria}))
    assert dev_gate.step_one_proof(tmp_path, "head")[0] == "pass"
    assert dev_gate.acceptance_proof(tmp_path, "head", 2) == (
        "pass",
        [
            "./dev accept all passed; every criterion due passed on H",
            "03-manifest-and-compiler/AC-16: not_built; due at Step 4 (03 §18.3)",
        ],
    )
    compiler = tmp_path / "03-manifest-and-compiler.json"
    original_compiler = compiler.read_text()
    failed = json.loads(original_compiler)
    failed["criteria"][15]["outcome"] = "fail"
    compiler.write_text(json.dumps(failed))
    assert dev_gate.acceptance_proof(tmp_path, "head", 2)[0] == "fail"
    compiler.write_text(original_compiler)
    assert dev_gate.step_one_proof(tmp_path, "another-head")[0] == "fail"
    record = tmp_path / "07-record.json"
    original = record.read_text()
    incomplete = json.loads(original)
    incomplete["criteria"][0]["outcome"] = "not_built"
    record.write_text(json.dumps(incomplete))
    assert dev_gate.step_one_proof(tmp_path, "head")[0] == "fail"
    assert dev_gate.acceptance_proof(tmp_path, "head", 2)[0] == "fail"
    record.write_text(original)
    key = "02-code-organization-and-build-protocol"
    path = tmp_path / f"{key}.json"
    report = json.loads(path.read_text())
    report["criteria"][11]["outcome"] = "not_built"
    path.write_text(json.dumps(report))
    assert dev_gate.step_one_proof(tmp_path, "head")[0] == "fail"
    path.unlink()
    assert dev_gate.step_one_proof(tmp_path, "head")[0] == "fail"
    suites = tmp_path / "tests/acceptance"
    shutil.copytree(
        ROOT / "tests/acceptance", suites, ignore=shutil.ignore_patterns("__pycache__", "data")
    )
    monkeypatch.setattr(dev_gate, "ROOT", tmp_path)
    suite_key = "06-provider-port-and-deep-agents-adapter"
    (suites / ("test_" + suite_key.replace("-", "_") + ".py")).unlink()
    (tmp_path / f"{suite_key}.json").unlink()
    outcome, errors = dev_gate.acceptance_proof(tmp_path, "head", 2)
    assert outcome == "fail"
    assert f"missing Step 2 acceptance suite for {suite_key}" in errors
    assert f"missing Step 2 acceptance report for {suite_key}" in errors


def f1_result():
    pins = tomllib.loads((ROOT / f1_evidence.PINS).read_text())["pins"]
    fixture = ROOT / f1_evidence.FIXTURE
    digest = f1_evidence.digest(b"example")
    report = {
        "commit": "head",
        "run_id": "00000000-0000-0000-0000-000000000001",
        "at": "2026-12-03T20:00:00Z",
        "accepted": True,
        "result": "completed",
        "model_kind": "scripted",
        "provider_cost_usd": 0,
        "manifest_sha256": f1_evidence.digest((fixture / "manifests/f1.yaml").read_bytes()),
        "model_seed_sha256": f1_evidence.digest(
            (fixture / "seed_f1/model/default@1.yaml").read_bytes()
        ),
        "model_body_hash": digest,
        "lock": {"count": 10, "hash": digest},
        "configuration_hash": digest,
        "plan_hash": digest,
        "provider_table_version": digest,
        "package_versions": pins,
        "units": {"scan_quick": "skipped", "triage": "skipped"},
        "sessions": {},
        "outputs": {},
        "entries_read": 50,
        "missionctl_first_page_positions": [12, 14],
    }
    for stage, names in f1_evidence.OUTPUTS.items():
        report["units"][stage] = "accepted"
        report["sessions"][stage] = {
            "provider": "provider:deep_agents",
            "pin": pins["deepagents"],
            "package_pins": pins.copy(),
            "model": "model:default@1",
            "model_body_hash": digest,
            "configuration_hash": digest,
            "instruction_hash": digest,
            "tools_hash": digest,
            "composition_hash": digest,
        }
        report["outputs"][stage] = {
            name: {
                "address": f"{stage}/attempt:1/session:1/entry:{number}",
                "size": 1,
                "opened_size": 1,
                "hash": digest,
                "opened_hash": digest,
                "state": "present",
            }
            for number, name in enumerate(sorted(names), 1)
        }
    return report


def test_step_two_runs_and_retains_a_separate_f1_after_acceptance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []
    result = f1_result()
    for path in (
        f1_evidence.PINS,
        f1_evidence.FIXTURE / "manifests/f1.yaml",
        f1_evidence.FIXTURE / "seed_f1/model/default@1.yaml",
    ):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / path, tmp_path / path)

    def dev(*args: str):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, "", "")

    def walk(*args: str):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, json.dumps(result), "")

    monkeypatch.setattr(dev_gate, "ROOT", tmp_path)
    monkeypatch.setattr(dev_gate, "dev", dev)
    monkeypatch.setattr(dev_gate, "run", walk)
    monkeypatch.setattr(dev_gate, "find_uv", lambda: "uv")
    gate = dev_gate.Gate(2, "MCB-14", head="head")
    assert dev_gate.line_3(gate)[0] == "fail"
    assert calls == [("up", "--fresh"), ("accept", "all")]
    assert not (tmp_path / dev_gate.F1_EVIDENCE).exists()
    monkeypatch.setattr(dev_gate, "acceptance_proof", lambda *args: ("pass", ["criteria passed"]))
    full = deepcopy(result)
    result.clear()
    result.update({k: full[k] for k in ("run_id", "result", "accepted", "model_kind")})
    assert dev_gate.line_3(gate)[0] == "fail"
    assert not (tmp_path / dev_gate.F1_EVIDENCE).exists()
    result.update(full)
    reports = tmp_path / "evidence/acceptance"
    reports.mkdir(parents=True)
    suite = reports / "05-engine.json"
    suite.write_bytes(b'{"criteria":[]}')
    assert dev_gate.line_3(gate)[0] == "pass"
    assert gate.acceptance_digests == {suite.name: f1_evidence.digest(suite.read_bytes())}
    assert calls[-1][-2:] == ("-m", "tests.acceptance.step_two_proof")
    assert json.loads((tmp_path / dev_gate.F1_EVIDENCE).read_text()) == result
    monkeypatch.setattr(dev_gate, "candidate_changes", lambda _: [])
    extra = reports / "08-other.json"
    extra.write_bytes(b"{}")
    changed = ("fail", ["the acceptance reports have changed since line 3"])
    assert dev_gate.line_5(gate) == changed
    extra.unlink()
    suite.write_bytes(b"stale")
    assert dev_gate.line_5(gate) == changed
    suite.unlink()
    assert dev_gate.line_5(gate) == changed
    (tmp_path / dev_gate.F1_EVIDENCE).write_text("{}")
    assert dev_gate.line_5(gate) == ("fail", ["the scripted F1 evidence has changed since line 3"])
    monkeypatch.setattr(
        dev_gate, "run", lambda *args: subprocess.CompletedProcess(args, 1, "", "failed")
    )
    assert dev_gate.line_3(gate)[0] == "fail"


def test_release_rejects_report_changed_during_the_cut(tmp_path, monkeypatch):
    subprocess.run(["git", "init", "--quiet"], check=True, cwd=tmp_path)
    monkeypatch.setattr(dev_gate, "ROOT", tmp_path)
    monkeypatch.setattr(dev_gate, "candidate_changes", lambda _: [])
    proof = tmp_path / dev_gate.F1_EVIDENCE
    proof.parent.mkdir(parents=True)
    proof.write_bytes(b"F1 readback\n")
    report = tmp_path / "evidence/acceptance/06-provider-port-and-deep-agents-adapter.json"
    report.parent.mkdir()
    report.write_bytes(b'{"commit":"head"}\n')
    gate = dev_gate.Gate(
        2,
        "MCB-14",
        head="head",
        lines=[dev_gate.Line(n, "") for n in range(1, 7)],
        f1_digest=f1_evidence.digest(proof.read_bytes()),
        acceptance_digests={report.name: f1_evidence.digest(report.read_bytes())},
    )

    def cut(*args):
        report.write_bytes(b'{"commit":"old"}\n')
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(dev_gate, "dev", cut)
    assert dev_gate.line_5(gate) == (
        "fail",
        [f"staged evidence/acceptance/{report.name} differs from line 3"],
    )


@pytest.mark.parametrize(
    ("path", "replacement"),
    [
        (("commit",), "stale"),
        (("sessions",), {}),
        (("package_versions", "deepagents"), "0.0.0"),
        (("sessions", "audit", "pin"), "0.0.0"),
        (("sessions", "plan", "model_body_hash"), f1_evidence.digest(b"other")),
        (("outputs", "merge"), {}),
        (("outputs", "audit", "findings", "opened_hash"), f1_evidence.digest(b"old")),
        (("outputs", "plan", "brief", "address"), "audit/attempt:1/session:1/entry:1"),
        (("missionctl_first_page_positions",), []),
        (("entries_read",), 0),
    ],
)
def test_step_two_refuses_incomplete_or_unrelated_f1_readback(path, replacement):
    report = f1_result()
    cursor = report
    for name in path[:-1]:
        cursor = cursor[name]
    cursor[path[-1]] = replacement
    with pytest.raises(ValueError):
        f1_evidence.validate(report, ROOT, "head")


def test_the_brief_holds_the_steps_specifications(tmp_path: Path) -> None:
    """A10 line 4: the brief holds "the step's specifications": those of the issues whose line
    `Step: <n>` is the step, by their folder and by the sections their "Specification" links."""
    specs = tmp_path / "specs"
    for key in ("02-build", "03-compiler", "05-engine"):
        (specs / "mc").mkdir(parents=True, exist_ok=True)
        (specs / "mc" / f"{key}.md").write_text(f"# {key}\n", encoding="utf-8")
    issues = {
        "02-build/MCB-1-one.md": "Step: 1 · Size: large\n\n## Specification\n\n"
        "[03, 7](../../mc/03-compiler.md#s7-x)\n\n## Done when\n",
        "05-engine/MCB-2-two.md": "Step: 2 · Size: large\n\n## Specification\n\n## Done when\n",
    }
    for path, text in issues.items():
        (specs / "issues" / path).parent.mkdir(parents=True, exist_ok=True)
        (specs / "issues" / path).write_text(text, encoding="utf-8")
    assert dev_gate.find_step_specifications(specs, 1) == ["02-build", "03-compiler"]
    assert dev_gate.find_step_specifications(specs, 2) == ["05-engine"]


@pytest.mark.parametrize(
    "argv",
    [[], ["1"], ["one", "--issue", "MCB-7"], ["1", "--issue", "step-1"], ["1", "--step", "MCB-7"]],
)
def test_a_gate_without_its_issue_is_refused(
    argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert dev_gate.main(argv) == 2
    assert "--issue MCB-<n>" in capsys.readouterr().err


def test_step_three_carries_only_ruled_criteria_and_reads_its_named_set(tmp_path: Path) -> None:
    """Defect: a `not_built` criterion passes gate 3 with no owner's ruling (FV-D261), or a named
    criterion passes line 3 with no run its walk drove (MCB-37, FV-D251)."""
    named = {f"{key}/{ac}" for key, ac in dev_gate.STEP_THREE_NAMED}
    reports = {}
    for key, count in dev_gate.STEP_THREE_CRITERIA.items():
        criteria = []
        for i in range(1, count + 1):
            row: dict[str, object] = {"id": f"AC-{i}", "outcome": "pass"}
            if f"{key}/AC-{i}" in named:
                row["runs"] = [{"run": f"run-{key}-{i}", "reads": ["show_run"]}]
            criteria.append(row)
        report = {"key": key, "commit": "head", "criteria": criteria}
        reports[f"{key}.json"] = json.dumps(report).encode()
    reports["03-manifest-and-compiler.json"] = reports["03-manifest-and-compiler.json"].replace(
        b'"AC-16", "outcome": "pass"', b'"AC-16", "outcome": "not_built"'
    )
    reports["11-context-provision.json"] = reports["11-context-provision.json"].replace(
        b'"AC-1", "outcome": "pass"', b'"AC-1", "outcome": "not_built"'
    )
    ruling = {"issue": "MCB-31", "ruling": "FV-D261", "reason": "the composer is carried"}
    carried = [{"criterion": "11-context-provision/AC-1", **ruling}]
    assert dev_gate.acceptance_proof(tmp_path, "head", 3, reports, all_suites=False)[0] == "fail"
    outcome, details = dev_gate.acceptance_proof(
        tmp_path, "head", 3, reports, all_suites=False, carried=carried
    )
    assert outcome == "pass", details
    assert any("AC-16: not_built; due at Step 4" in d for d in details)
    outcome, lines = dev_gate.step_three_proof(reports, carried)
    assert outcome == "pass", lines
    assert "named 11-context-provision/AC-1: carried by FV-D261 (MCB-31)" in lines
    assert dev_gate.step_three_proof(reports, [])[0] == "fail"
    runs = b'"runs": [{"run": "run-09-subagents-1", '
    bare = reports["09-subagents.json"].replace(runs, b'"x": [{')
    assert dev_gate.step_three_proof({**reports, "09-subagents.json": bare}, carried)[0] == "fail"
    # At step 4, 03's AC-16 is due: reported `not_built`, it fails.
    assert (
        dev_gate.acceptance_proof(tmp_path, "head", 4, reports, all_suites=False, carried=carried)[
            0
        ]
        == "fail"
    )
