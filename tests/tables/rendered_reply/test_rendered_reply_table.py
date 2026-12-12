"""The one runner of the rendered reply's table of cases (U17; plan SPEC §10).

Each case is one file of `cases/`, named for the behaviour it earns, with a `group`, what is given,
and what is expected. The runner builds what the case gives and compares; it never computes an
expected value.

The groups:

- `next_line`: `surface`, `line` and `commands` (each `{name, words, flags, document_field}`, a
  flag `{field, form}` whose flag is `--` and the field with `_` written `-`); then `shown`.
- `rendered`: `headline`, `lines`, `next`, `surface`, `request_id` and `commands`; then `text`.
- `refused`: `title`, `refusals` (each `{code, reason, where, what, why, fix}`) and
  `request_id`; then `text`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from mission_control.domain.surface.edge_types import Hash, Refusal, Remedy
from mission_control.domain.surface.operation_spec import Rendered
from mission_control.domain.surface.rendered_reply import next_line_for, refused_text, rendered_text
from mission_control.domain.surface.surface_generator import CommandSpec, FlagSpec

Case = dict[str, Any]
CASES = Path(__file__).resolve().parent / "cases"
ZERO = "sha256:" + "0" * 64


def build_commands(case: Case) -> dict[str, CommandSpec]:
    """The `missionctl` commands a case gives, by name."""
    commands = {}
    for item in case.get("commands", []):
        flags = tuple(
            FlagSpec(
                flag="--" + flag["field"].replace("_", "-"),
                field=flag["field"],
                form=flag.get("form", "value"),
                required=False,
            )
            for flag in item.get("flags", [])
        )
        commands[item["name"]] = CommandSpec(
            name=item["name"],
            flags=flags,
            document_field=item.get("document_field"),
            local=False,
            words=tuple(item["words"]),
        )
    return commands


def build_refusal(item: dict[str, Any]) -> Refusal:
    return Refusal(
        code=item["code"],
        reason=item.get("reason"),
        where=item.get("where", ""),
        what=item["what"],
        why=item["why"],
        retry_safe=False,
        remedy=Remedy(text=item["fix"]),
        see=f"refusal:{item['code']}",
        kind="fixable",
        fingerprint=Hash(ZERO),
        detail_ref=None,
    )


def run_next_line(case: Case) -> None:
    assert next_line_for(case["surface"], case["line"], build_commands(case)) == case["shown"]


def run_rendered(case: Case) -> None:
    rendered = Rendered(
        headline=case["headline"],
        lines=tuple(case.get("lines", [])),
        next=tuple(case.get("next", [])),
    )
    text = rendered_text(rendered, case["request_id"], case["surface"], build_commands(case))
    assert text == case["text"].rstrip("\n")


def run_refused(case: Case) -> None:
    refusals = tuple(build_refusal(item) for item in case["refusals"])
    assert refused_text(case["title"], refusals, case["request_id"]) == case["text"].rstrip("\n")


RUNNERS = {"next_line": run_next_line, "rendered": run_rendered, "refused": run_refused}


def list_cases() -> list[Any]:
    found = []
    for path in sorted(CASES.glob("*.yaml")):
        case = yaml.safe_load(path.read_text(encoding="utf-8"))
        found.append(pytest.param(case, id=f"{case['group']}:{path.stem}"))
    return found


@pytest.mark.parametrize("case", list_cases())
def test_rendered_reply_table(case: Case) -> None:
    RUNNERS[case["group"]](case)
