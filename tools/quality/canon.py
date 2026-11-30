"""The Canon enforcer: `canon.source` (00, 7.1 and A2; 02, 7.3).

    ./dev check canon [--root <path>] [--base <commit>] [--step <n>]

`canon.source` holds `canon/` to its record, `canon/SOURCE.toml` (`tools/canon/source.py`): a file
that differs from its hash, a listed file that is missing and a file the record does not list are
one line each, in 02's form. It exits 2 when the rule could not run, otherwise 1 with any line,
otherwise 0. It needs no stack, no network and no research workspace. Standard library only.

It takes 7.3's arguments from `_enforcer.parse_arguments`, as every enforcer does, and runs its
rule itself rather than through `_enforcer.run_enforcer`: where 5.2 and A1 exit 2, the line they
print is a line of the rule, on stdout and beside the other rule's lines, which the stderr message
of `EnforcerError` cannot carry.

The enforcer's second rule, `canon.name` (00, A1), is built in `tools/canon/names.py` and waits for
the canon: on this repository it refuses eight members of the contract package's CHECK lists that
no closed set of the canon holds, which 00's build questions put to the interviewer. By John's
ruling of 2026-11-30 it joins this enforcer, with its planted violation and its cases, in the pull
that brings those names (MCB-4's ledger, `parked/`).
"""

from __future__ import annotations

import sys
from pathlib import Path

from _enforcer import parse_arguments

REPOSITORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY / "tools" / "canon"))

from names import CanonUnreadable  # noqa: E402 (tools/canon is not a package)
from source import check_source  # noqa: E402

ENFORCER = "canon"
RULES = ("source",)


def main(argv: list[str]) -> int:
    context = parse_arguments(ENFORCER, RULES, argv)
    if isinstance(context, int):
        return context
    try:
        lines = [violation.text() for violation in check_source(context.root)]
    except CanonUnreadable as error:
        print(error)
        return 2
    for text in lines:
        print(text)
    return 1 if lines else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
