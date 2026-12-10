"""Defect: a name added on purpose cannot pass `canon.name` without another repository's change, or
`./dev canon adopt` records a name the canon writes another way.

`./dev canon adopt` (tools/dev/canon_local.py) writes `canon-local.toml`, which `canon.name` merges
into canon/ (docs/CHECKS.md). The test copies this repository's canon/ into a scratch tree, declares
new names in its registry snapshot and its domain beside one the canon spells otherwise, and runs
the real command and the real Canon enforcer on it.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "canon"))
sys.path.append(str(ROOT / "tools" / "quality"))  # after the standard library: _launch.py

from _enforcer import enforcer_command  # noqa: E402 (the enforcers' folder is not a package)
from names import (  # noqa: E402 (tools/canon is not a package)
    LOCAL,
    check_names,
    declared_names,
    load_canon,
    load_local,
    merge_local,
)

# A new operation with a request field (its object is new too), a new refusal code, two new members,
# and "Pending", which the canon writes `pending`: the code must take that spelling.
SNAPSHOT = {
    "entries": {
        "prepare_review_edit": {
            "request_schema": {"properties": {"review_ref": {"type": "string"}}},
            "reply_schema": {"properties": {}},
        }
    },
    "codes": {"WORKFLOW_NAME_MISMATCH": {}},
}
DOMAIN = (
    'from typing import Literal\n\nEffect = Literal["starts_work", "remote_reads", "Pending"]\n'
)
ADOPTED = {
    f"canon adopt: adopted {what}"
    for what in (
        "operation prepare_review_edit (.generated/registry.json)",
        "field review_ref of prepare_review_edit request (.generated/registry.json)",
        "refusal code WORKFLOW_NAME_MISMATCH (.generated/registry.json)",
        "member starts_work (src/mission_control/domain/effects.py:3)",
        "member remote_reads (src/mission_control/domain/effects.py:3)",
    )
}
SPELLED = (
    "canon.name: src/mission_control/domain/effects.py:3: member Pending is spelled another way; "
    "the canon writes pending (canon/closed-sets.yaml, canon/state-machines.yaml)"
)


def make_tree(root: Path) -> None:
    shutil.copytree(ROOT / "canon", root / "canon")
    (root / ".generated").mkdir()
    (root / ".generated" / "registry.json").write_text(json.dumps(SNAPSHOT), encoding="utf-8")
    domain = root / "src" / "mission_control" / "domain"
    domain.mkdir(parents=True)
    (domain / "effects.py").write_text(DOMAIN, encoding="utf-8")


def run_adopt(root: Path) -> list[str]:
    command = [sys.executable, "-X", "utf8", str(ROOT / "tools" / "dev" / "canon_local.py")]
    done = subprocess.run(
        [*command, "adopt", "--root", str(root), "--why", "U01: publish the review edit"],
        capture_output=True, text=True, encoding="utf-8", check=False,
    )  # fmt: skip
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout.splitlines()


def failing_lines(root: Path) -> list[str]:
    canon = merge_local(load_canon(root / "canon"), load_local(root))
    return [line.text() for line in check_names(canon, declared_names(root, frozenset()))]


def test_adopt_records_new_names_and_leaves_another_spelling_failing(tmp_path: Path) -> None:
    make_tree(tmp_path)
    # The operation, the code, two members, the request object the canon lacks, and "Pending".
    assert len(failing_lines(tmp_path)) == 6

    printed = run_adopt(tmp_path)

    assert set(printed) >= ADOPTED
    assert not any("Pending" in line for line in printed if "adopted" in line)
    entries = load_local(tmp_path)
    assert len(entries) == 5
    assert {entry.why for entry in entries} == {"U01: publish the review edit"}
    assert failing_lines(tmp_path) == [SPELLED]
    written = (tmp_path / LOCAL).read_bytes()
    again = run_adopt(tmp_path)
    assert "canon adopt: nothing to adopt; canon-local.toml is unchanged" in again
    assert (tmp_path / LOCAL).read_bytes() == written
    enforcer = subprocess.run(
        enforcer_command("canon", "--root", str(tmp_path)),
        capture_output=True, text=True, encoding="utf-8", check=False,
    )  # fmt: skip
    assert enforcer.returncode == 1, enforcer.stdout + enforcer.stderr
    assert enforcer.stdout.splitlines() == [SPELLED]
    assert "./dev canon adopt" in enforcer.stderr
