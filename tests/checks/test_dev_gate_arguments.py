"""Defect: `./dev gate` runs with no gate issue, or with a `Refs:` that is no id, so its release
commit is refused by `commits.trailers` at line 5 after the gate has cut the release (02, A10:
"the gate's commits name it"; 9.6).

Only the arguments are judged: no line of a gate runs here (the real gate is MCB-7's).
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "dev"))

import dev_gate  # noqa: E402 (tools/dev is not a package)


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
