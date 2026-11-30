"""The one runner of the canon's table of cases (specification 00, section 18.4).

Each case is one file of `cases/`, named for the behaviour it earns, with a `group` and its inputs,
and then what is expected: `exit`, and the `lines` printed, exactly and in order, or the `text`
(or `files`) produced, and the `notes` where a case gives them. The runner never computes an
expected value.

- `names`: `tree` maps a path to its text. The runner writes the tree into a temporary folder and,
  unless `source: as-given`, writes `canon/SOURCE.toml` for the tree's `canon/` files (the record a
  pull would write), with the `commit` and `date` of `record` where the case gives them; then the
  files of `edits` over the tree, as a hand edit after the pull; then it runs
  `tools/quality/canon.py --root <tree>` and compares the exit, the lines of stdout and, where the
  case gives `notes`, the lines of stderr.
- `machines`: `machines_toml` and `state_machines` (the text of `canon/state-machines.yaml`), and
  the other files of `tree` (a stale table of `tests/tables/machines/`); `machines.write_tables`
  runs on a temporary tree; `files` (path to text, or null for a file to delete) or `lines` with
  `exit: 1`.
- `cards`: `cards` (card path, relative to the research workspace, to its whole text) for
  `cards.check_cards`, with `lines` (none for a valid card); or `cards_yaml` (the text of
  `canon/cards.yaml`) for `cards.write_feature_keys`, with `text`.
- `retired`: `retired_yaml` and `readings_toml`; `retired.write_retired_names` gives `text` and
  `notes`, or `lines` with `exit: 1`. Or `naming_md`, the text of the naming conventions, for
  `retired.make_retired_yaml` (5.9), which gives the `text` of `canon/retired.yaml` or `lines`
  with `exit: 1`.

For the pure groups, `exit` is 0 when a text is expected, 1 for refused lines, 2 for a file that
cannot be read.
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
CASES = Path(__file__).resolve().parent / "cases"
CANON_ENFORCER = ROOT / "tools" / "quality" / "canon.py"
SOURCE_COMMIT = "0" * 40
SOURCE_DATE = "2026-11-29T22:43:34-05:00"

sys.path.insert(0, str(ROOT / "tools" / "canon"))
import cards  # noqa: E402 (tools/canon is a folder of modules, not a package)
import machines  # noqa: E402
import pull  # noqa: E402
import retired  # noqa: E402
from names import CanonUnreadable, Refusal  # noqa: E402

Case = dict[str, Any]
Seen = dict[str, Any]


def list_cases() -> list[Any]:
    found = []
    for path in sorted(CASES.glob("*.yaml")):
        case = yaml.safe_load(path.read_text(encoding="utf-8"))
        found.append(pytest.param(path, id=f"{case['group']}:{path.stem}"))
    return found


def write_tree(tree: Path, files: dict[str, str]) -> None:
    for path, text in files.items():
        target = tree / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode("utf-8"))


def write_source(tree: Path, record: dict[str, str]) -> None:
    """The record a pull would write: every file of the tree's `canon/`, hashed, with the case's
    `commit` and `date` where it gives them."""
    canon = tree / "canon"
    lines = [
        "# canon/SOURCE.toml: written by ./dev canon pull. Never edited by hand.",
        f'commit = "{record.get("commit", SOURCE_COMMIT)}"',
        f'date = "{record.get("date", SOURCE_DATE)}"',
        "",
        "[files]",
    ]
    if canon.is_dir():
        for file in sorted(canon.iterdir()):
            if file.is_file() and file.name != "SOURCE.toml":
                digest = hashlib.sha256(file.read_bytes()).hexdigest()
                lines.append(f'"{file.name}" = "sha256:{digest}"')
    canon.mkdir(parents=True, exist_ok=True)
    (canon / "SOURCE.toml").write_bytes(("\n".join(lines) + "\n").encode("utf-8"))


def run_case(call: Callable[[], Seen]) -> Seen:
    """Run a pure group's call, and give its result in the case's terms."""
    try:
        return {"exit": 0, "lines": [], **call()}
    except Refusal as refusal:
        return {"exit": 1, "lines": refusal.lines}
    except CanonUnreadable as unreadable:
        return {"exit": 2, "lines": [str(unreadable)]}


def run_names(case: Case, tree: Path) -> Seen:
    write_tree(tree, case.get("tree") or {})
    if case.get("source") != "as-given":
        write_source(tree, case.get("record") or {})
    write_tree(tree, case.get("edits") or {})
    if not CANON_ENFORCER.is_file():
        pytest.fail(f"{CANON_ENFORCER.relative_to(ROOT)} does not exist")
    done = subprocess.run(
        [sys.executable, "-X", "utf8", str(CANON_ENFORCER), "--root", str(tree)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    return {
        "exit": done.returncode,
        "lines": done.stdout.splitlines(),
        "notes": done.stderr.splitlines(),
    }


def run_machines(case: Case, tree: Path) -> Seen:
    write_tree(
        tree,
        {
            **(case.get("tree") or {}),
            machines.MACHINES_TOML: case["machines_toml"],
            machines.STATE_MACHINES_YAML: case["state_machines"],
        },
    )
    return run_case(lambda: {"files": machines.write_tables(tree)})


def run_cards(case: Case, tree: Path) -> Seen:
    if "cards" in case:
        lines = cards.check_cards(case["cards"])
        return {"exit": 1 if lines else 0, "lines": lines}
    write_tree(tree, {cards.CARDS_YAML: case["cards_yaml"]})
    return run_case(lambda: {"text": cards.write_feature_keys(tree)[cards.FEATURE_KEYS_PY]})


def run_retired(case: Case, tree: Path) -> Seen:
    if "naming_md" in case:
        return run_case(lambda: {"text": retired.make_retired_yaml(case["naming_md"], pull.NAMING)})
    write_tree(
        tree,
        {
            retired.RETIRED_YAML: case["retired_yaml"],
            retired.READINGS_TOML: case["readings_toml"],
        },
    )

    def call() -> Seen:
        files, notes = retired.write_retired_names(tree)
        return {"text": files[retired.RETIRED_NAMES_TOML], "notes": notes}

    return run_case(call)


RUNNERS: dict[str, Callable[[Case, Path], Seen]] = {
    "names": run_names,
    "machines": run_machines,
    "cards": run_cards,
    "retired": run_retired,
}
EXPECTED = ("exit", "lines", "text", "files", "notes")


@pytest.mark.parametrize("path", list_cases())
def test_case(path: Path, tmp_path: Path) -> None:
    case = yaml.safe_load(path.read_text(encoding="utf-8"))
    seen = RUNNERS[case["group"]](case, tmp_path / "tree")
    expected = {key: case[key] for key in EXPECTED if key in case}
    expected.setdefault("lines", [])
    assert {key: seen.get(key) for key in expected} == expected
