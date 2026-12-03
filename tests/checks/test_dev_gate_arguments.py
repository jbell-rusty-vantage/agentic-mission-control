"""Defect: `./dev gate` runs with no gate issue, or with a `Refs:` that is no id, so its release
commit is refused by `commits.trailers` at line 5 after the gate has cut the release (02, A10:
"the gate's commits name it"; 9.6).

Only the arguments are judged: no line of a gate runs here (the real gate is MCB-7's).
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "dev"))

import dev_gate  # noqa: E402 (tools/dev is not a package)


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


def test_step_one_requires_all_31_passes_at_head(tmp_path: Path) -> None:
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
    assert dev_gate.step_one_proof(tmp_path, "another-head")[0] == "fail"
    record = tmp_path / "07-record.json"
    original = record.read_text()
    incomplete = json.loads(original)
    incomplete["criteria"][0]["outcome"] = "not_built"
    record.write_text(json.dumps(incomplete))
    assert dev_gate.step_one_proof(tmp_path, "head")[0] == "fail"
    record.write_text(original)
    key = "02-code-organization-and-build-protocol"
    path = tmp_path / f"{key}.json"
    report = json.loads(path.read_text())
    report["criteria"][11]["outcome"] = "not_built"
    path.write_text(json.dumps(report))
    assert dev_gate.step_one_proof(tmp_path, "head")[0] == "fail"
    path.unlink()
    assert dev_gate.step_one_proof(tmp_path, "head")[0] == "fail"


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
