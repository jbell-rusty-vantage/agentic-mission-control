"""The Documents enforcer: the code map is what `./dev docs` writes (02, 5.2, 7.4; R-02-53).

    ./dev check documents [--root <path>]

- `map`: `docs/CODE-MAP.md` is not `render_code_map` of `.sdlc/modules.json`. It is
  `./dev docs --check`. While either file is on the waiting list the rule holds nothing (7.1).

`render_code_map` is the one writer of the map: `./dev docs` writes its text.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Iterator

from _enforcer import Context, EnforcerError, Violation, run_enforcer
from _tree import Tree

ENFORCER = "documents"
RULES = ("map",)
MODULES = ".sdlc/modules.json"
CODE_MAP = "docs/CODE-MAP.md"
KEYS = ("name", "specification", "layer", "paths", "purpose", "tests", "verify")


def read_modules(text: str) -> list[dict[str, object]]:
    """The entries of `.sdlc/modules.json`, each with every key of 5.2."""
    try:
        entries = json.loads(text)
    except json.JSONDecodeError as error:
        raise EnforcerError(f"{MODULES} does not parse: {error}") from error
    if not isinstance(entries, list):
        raise EnforcerError(f"{MODULES} is not a JSON array of entries")
    for number, entry in enumerate(entries, start=1):
        missing = [key for key in KEYS if not isinstance(entry, dict) or key not in entry]
        if missing:
            raise EnforcerError(f'{MODULES}: entry {number} has no key "{missing[0]}"')
        if not isinstance(entry["paths"], list) or not entry["paths"]:
            raise EnforcerError(f"{MODULES}: entry {number}: paths is not a list of paths")
    return entries


def listed(values: object) -> str:
    items = values if isinstance(values, list) else []
    return ", ".join(f"`{item}`" for item in items) or "none"


def render_code_map(entries: list[dict[str, object]]) -> str:
    """The code map, one section for each module in the order of the file (5.2)."""
    lines = [
        "---",
        "type: Code Map",
        "title: Code map",
        "description: Code map of the modules, their homes, roles and executable checks.",
        "tags: [implementation, code, tests, verification]",
        "---",
        "# Code map",
        "",
        "Written by `./dev docs` from `.sdlc/modules.json`; never edited by hand (02, 5.2). One",
        "section for each module that is built: its home first among its paths.",
        "",
        "Start with the [operation index](../features/operations.md) for a handler and its SQL,",
        "[environment](ENVIRONMENT.md) for process settings or [vocabulary](VOCABULARY.md)",
        "for state transitions. Follow an operation from `application/domains.py` under",
        "`src/mission_control/` to its service. Domain rules decide, application ports describe",
        "I/O, adapters implement those ports and bootstrap wires them to the processes.",
    ]
    for entry in entries:
        lines += [
            "",
            f"## {entry['name']}",
            "",
            f"{entry['purpose']}",
            "",
            f"- Specification: `{entry['specification']}`",
            f"- Layer: {entry['layer']}",
            f"- Paths: {listed(entry['paths'])}",
            f"- Tests: {listed(entry['tests'])}",
            f"- Verify: {listed(entry['verify'])}",
        ]
    return "\n".join(lines) + "\n"


def find_violations(context: Context) -> Iterator[Violation]:
    tree = Tree(context)
    if not tree.exists(MODULES) or not tree.is_read(MODULES) or not tree.is_read(CODE_MAP):
        return
    expected = render_code_map(read_modules(tree.read_text(MODULES)))
    if not tree.exists(CODE_MAP) or tree.read_text(CODE_MAP).replace("\r\n", "\n") != expected:
        yield Violation("map", CODE_MAP, f"not what ./dev docs writes from {MODULES}")


if __name__ == "__main__":
    sys.exit(run_enforcer(ENFORCER, RULES, find_violations))
