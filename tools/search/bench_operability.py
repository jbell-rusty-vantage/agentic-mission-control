#!/usr/bin/env python3
"""Score how far AGENTS.md, ./dev and the feature maps answer the owner's operability questions.

The deterministic half of the evaluation of MCB-16 (the archived design's section 4.5, AS-D65):
`tools/search/cases/operability.yaml` holds the questions and what a right answer holds. For each
case it scores three things, each a share from 0 to 1:

- route: `./dev search` ranks one of the case's `route` pages within its first five results;
- reach: each command, path and fact of the case appears on the pages that answer it, the case's
  `route` pages, or in the help `./dev` prints (`tools/dev/dev_cli.py`'s docstring, and every
  `help=` and `description=` of the parsers of `dev_cli.py`, `runs.py` and `stack.py`, and the
  `*_COMMANDS` tables) or in `skills/mission-control/entries.json`, missionctl's list;
- valid: each `./dev <command>` is a command of ./dev, each `missionctl <operation>` is on the CLI,
  and each path exists. Commands and operations are read as the features enforcer reads them
  (`tools/quality/features.py`), so the bench and the check judge the same registry.

A case's score is the mean of the three; the bench's is the sum over the cases, out of their count.
The blind agent pass (an agent given only AGENTS.md and the questions, judged by hand) is the other
half; its record is in the issue's ledger.

Unlike the search's known questions, which run only when the search changes (7.4), this bench runs
in every `./dev check` (`tests/checks/test_runners_and_maps.py`): it measures the documents, and a
change to any document an agent reads is what it must see (MCB-16; 02's build questions, entry 70).

    python tools/search/bench_operability.py [--root PATH] [--json]
    python tools/search/bench_operability.py --gate      exit 1 when a case or the total falls
                                                         below operability-baseline.json
    python tools/search/bench_operability.py --write-baseline   only with a change that explains it

The search ranks without the specifications (`DEV_SPECS_DIR` is ignored), so the score is the same
on every machine. Runs in the repository's environment (YAML).
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).resolve().parent
REPOSITORY = HERE.parents[1]
CASES = HERE / "cases" / "operability.yaml"
BASELINE = HERE / "cases" / "operability-baseline.json"
WITHIN = 5
HELP_SOURCES = ("dev_cli.py", "runs.py", "stack.py")  # the parsers of ./dev, in tools/dev/
sys.path.insert(0, str(HERE))
sys.path.append(str(REPOSITORY / "tools" / "quality"))  # appended: see tools/quality/_launch.py
import search  # noqa: E402 (tools/search is not a package)
from features import read_dev_commands_at, read_registry_at  # noqa: E402


def flatten(text: str) -> str:
    return " ".join(text.split()).lower()


def read_page(root: Path, page: str) -> str:
    path = root / page
    return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""


def read_help(root: Path) -> str:
    """What `./dev --help` and each command's `--help` print, read without running them: the
    docstring of `dev_cli.py`, every `help=` and `description=` text of the three parsers, and
    the `*_COMMANDS` tables of `dev_cli.py`."""
    pieces: list[str] = []
    for name in HELP_SOURCES:
        path = root / "tools" / "dev" / name
        if not path.is_file():
            continue
        module = ast.parse(path.read_text(encoding="utf-8"))
        if name == "dev_cli.py":
            pieces.append(ast.get_docstring(module) or "")
        for node in ast.walk(module):
            if isinstance(node, ast.keyword) and node.arg in ("help", "description"):
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                    pieces.append(node.value.value)
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict):
                if any(
                    isinstance(t, ast.Name) and t.id.endswith("_COMMANDS") for t in node.targets
                ):
                    pieces += [
                        v.value
                        for v in node.value.values
                        if isinstance(v, ast.Constant) and isinstance(v.value, str)
                    ]
    pieces.append(read_page(root, "skills/mission-control/entries.json"))
    return "\n".join(pieces)


def read_cli_operations(root: Path) -> set[str]:
    return {
        name
        for name, entry in read_registry_at(root).items()
        if "cli" in (entry.get("surfaces") or [])  # type: ignore[operator]
    }


def is_valid_command(command: str, dev: frozenset[str], cli: set[str]) -> bool:
    words = command.split()
    if words[0] == "./dev":
        return len(words) > 1 and words[1] in dev
    if words[0] == "missionctl":
        # `missionctl <domain> <verb...>`: the longest run of leading words that names a command.
        leading = []
        for word in words[1:]:
            if not re.fullmatch(r"[a-z][a-z0-9]*", word):  # a flag, a path or an old `a_b` name
                break
            leading.append(word)
        return any("_".join(leading[:length]) in cli for length in range(len(leading), 0, -1))
    return False


def score_case(
    root: Path, case: dict[str, Any], help_text: str, dev: frozenset[str], cli: set[str]
) -> dict[str, Any]:
    ranked = [doc.path for doc in search.find(root, case["words"], WITHIN)]
    routed = any(path in case["route"] for path in ranked)
    readable = flatten(" ".join([help_text, *(read_page(root, p) for p in case["route"])]))
    items = [*case["commands"], *case["paths"], *case["facts"]]
    missing = [item for item in items if flatten(item) not in readable]
    invalid = [c for c in case["commands"] if not is_valid_command(c, dev, cli)]
    invalid += [p for p in case["paths"] if not (root / p).exists()]
    checks = len(case["commands"]) + len(case["paths"])
    reach = 1.0 if not items else 1 - len(missing) / len(items)
    valid = 1.0 if not checks else 1 - len(invalid) / checks
    return {
        "id": case["id"],
        "partition": case["partition"],
        "route": 1.0 if routed else 0.0,
        "reach": round(reach, 3),
        "valid": round(valid, 3),
        "score": round((float(routed) + reach + valid) / 3, 3),
        "ranked": ranked,
        "missing": missing,
        "invalid": invalid,
    }


def run(root: Path) -> dict[str, Any]:
    """Score every case. The search ranks without the specifications: `DEV_SPECS_DIR` is unset for
    the run and given back after, so a caller's environment is as it was."""
    cases = yaml.safe_load(CASES.read_text(encoding="utf-8"))["cases"]
    help_text = read_help(root)
    dev, cli = read_dev_commands_at(root), read_cli_operations(root)
    specifications = os.environ.pop("DEV_SPECS_DIR", None)
    try:
        records = [score_case(root, case, help_text, dev, cli) for case in cases]
    finally:
        if specifications is not None:
            os.environ["DEV_SPECS_DIR"] = specifications
    by_partition = {}
    for partition in ("screening", "heldout"):
        chosen = [r for r in records if r["partition"] == partition]
        by_partition[partition] = round(sum(r["score"] for r in chosen), 3)
    return {
        "total": round(sum(r["score"] for r in records), 3),
        "out_of": len(records),
        "partitions": by_partition,
        "cases": records,
    }


def gate(result: dict[str, Any], baseline: dict[str, Any]) -> list[str]:
    """What fell below the baseline: the total, or any case's score."""
    fell = []
    if result["total"] + 1e-9 < baseline["total"]:
        fell.append(f"total {result['total']} < baseline {baseline['total']}")
    was = {case["id"]: case["score"] for case in baseline["cases"]}
    for case in result["cases"]:
        if case["id"] in was and case["score"] + 1e-9 < was[case["id"]]:
            fell.append(
                f"{case['id']} {case['score']} < baseline {was[case['id']]}:"
                f" missing {case['missing']}, invalid {case['invalid']},"
                f" ranked {case['ranked']}"
            )
    return fell


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--root", type=Path, default=REPOSITORY, help="the tree to score")
    parser.add_argument("--json", action="store_true", help="the whole result as JSON")
    parser.add_argument("--gate", action="store_true", help="fail below the baseline")
    parser.add_argument("--write-baseline", action="store_true", help="record this run")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    result = run(args.root.resolve())
    if args.write_baseline:
        kept = {
            **result,
            "cases": [
                {k: c[k] for k in ("id", "score", "route", "reach", "valid")}
                for c in result["cases"]
            ],
        }
        BASELINE.write_text(json.dumps(kept, indent=2) + "\n", encoding="utf-8", newline="\n")
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        for case in result["cases"]:
            gaps = case["missing"] + case["invalid"]
            print(
                f"{case['id']:>4} {case['score']:.3f}  route {case['route']:.0f}"
                f"  reach {case['reach']:.2f}  valid {case['valid']:.2f}"
                + (f"  gaps {gaps}" if gaps else "")
            )
        print(f"total {result['total']} of {result['out_of']}  {result['partitions']}")
    if args.gate:
        fell = gate(result, json.loads(BASELINE.read_text(encoding="utf-8")))
        for line in fell:
            print(f"operability: {line}", file=sys.stderr)
        return 1 if fell else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
