"""The Canon enforcer: `canon.source` (00, 7.1 and A2; 02, 7.3).

    ./dev check canon [--root <path>] [--base <commit>] [--step <n>]

`canon.source` holds `canon/` to its record, `canon/SOURCE.toml` (`tools/canon/source.py`): a file
that differs from its hash, a listed file that is missing and a file the record does not list are
one line each, in 02's form. It exits 2 when the rule could not run, otherwise 1 with any line,
otherwise 0. It needs no stack, no network and no research workspace. Standard library only.

The enforcer's second rule, `canon.name` (00, A1), is built in `tools/canon/names.py` and waits for
the canon: on this repository it refuses eight members of the contract package's CHECK lists that
no closed set of the canon holds, which 00's build questions put to the interviewer. By John's
ruling of 2026-11-30 it joins this enforcer, with its planted violation and its cases, in the pull
that brings those names (MCB-4's ledger, `parked/`).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY / "tools" / "canon"))

from names import CanonUnreadable  # noqa: E402 (tools/canon is not a package)
from source import check_source  # noqa: E402

ENFORCER = "canon"
RULES = ("source",)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog=f"./dev check {ENFORCER}")
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="the tree to read")
    parser.add_argument("--base", help="read by no rule of this enforcer")
    parser.add_argument("--step", type=int, help="read by no rule of this enforcer")
    parser.add_argument("--rules", action="store_true", help="print the rule names, one a line")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    if args.rules:
        print("\n".join(RULES))
        return 0
    if not args.root.is_dir():
        print(f"{ENFORCER}: the root {args.root} is not a folder", file=sys.stderr)
        return 2
    try:
        lines = [violation.text() for violation in check_source(args.root.resolve())]
    except CanonUnreadable as error:
        print(error)
        return 2
    for text in lines:
        print(text)
    return 1 if lines else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
