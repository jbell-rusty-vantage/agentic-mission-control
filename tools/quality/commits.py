"""Check commit provenance for an explicit range or message file.

    ./dev check commits [<range>] [--message-file <file>] [--root <path>]

- `trailers`: a commit message whose `Refs:` or `Decisions:` trailer the record's tool refuses:
  `blr check --message-file <file>`, with `BLR_CHECK=block`. With `--message-file` (the
  `commit-msg` hook) the one message; with a range, every commit of it; with neither, nothing.

The record's tool is `find_blr`'s. Where it is fetched from for `uv.lock` and CI is O-02-11, open.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path

from _enforcer import Context, EnforcerError, Violation, parse_arguments

ENFORCER = "commits"
RULES = ("trailers",)
REPOSITORY = Path(__file__).resolve().parents[2]
REFUSED = "blr check refused the trailers"  # 5.9's words, then the record tool's line


def find_blr() -> str:
    """The record's tool: on PATH; in this repository's environment, once `uv.lock` pins it; else
    in the environment of the record's checkout beside this repository. That last place is a
    stopgap of O-02-11 (where `blr` is fetched from): it goes when `uv.lock` pins `blr`."""
    beside = REPOSITORY.parent / "belllabs-record" / ".venv"
    for candidate in (
        shutil.which("blr"),
        *(venv / folder / name for venv in (REPOSITORY / ".venv", beside)
          for folder, name in (("Scripts", "blr.exe"), ("bin", "blr"))),
    ):  # fmt: skip
        if candidate and Path(candidate).is_file():
            return str(candidate)
    raise EnforcerError(
        "the record's tool `blr` is not on PATH, in the repository's environment, nor in "
        f"{beside}; where it is fetched from is O-02-11 (02, 19.1)"
    )


def read_refusal(blr: str, message_file: Path) -> str | None:
    """The record tool's line when it refuses the message's trailers (exit 1), or None when it
    accepts them (exit 0). Any other exit is a tool that did not run: EnforcerError, exit 2."""
    done = subprocess.run(
        [blr, "check", "--message-file", str(message_file)],
        env={**os.environ, "BLR_CHECK": "block"},
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    said = [line.strip() for line in (done.stdout + done.stderr).splitlines() if line.strip()]
    if done.returncode == 0:
        return None
    if done.returncode != 1:
        raise EnforcerError(f"blr check exited {done.returncode}: {said[-1] if said else ''}")
    return said[0] if said else "no line"


def check_message_file(file: Path) -> Iterator[Violation]:
    if not file.is_file():
        raise EnforcerError(f"the message file {file} does not exist")
    refusal = read_refusal(find_blr(), file)
    if refusal is not None:
        yield Violation("trailers", file.name, f"{REFUSED}: {refusal}")


def check_range(context: Context, commit_range: str) -> Iterator[Violation]:
    hashes = context.run_git("rev-list", "--reverse", commit_range).split()
    if not hashes:
        return
    blr = find_blr()
    with tempfile.TemporaryDirectory() as folder:
        for commit in hashes:
            file = Path(folder) / "message.txt"
            file.write_text(context.run_git("log", "-1", "--format=%B", commit), encoding="utf-8")
            refusal = read_refusal(blr, file)
            if refusal is not None:
                yield Violation("trailers", commit[:7], f"{REFUSED}: {refusal}")


def add_own_arguments(parser: argparse.ArgumentParser) -> None:
    """7.4's arguments of `./dev check commits`, beside 7.3's."""
    parser.add_argument("range", nargs="?", help="the commits to check, such as origin/main..HEAD")
    parser.add_argument("--message-file", type=Path, help="one message: the commit-msg hook's")


def main(argv: list[str]) -> int:
    taken: dict[str, object] = {}
    context = parse_arguments(ENFORCER, RULES, argv, own=add_own_arguments, taken=taken)
    if isinstance(context, int):
        return context
    message_file = taken.get("message_file")
    commit_range = taken.get("range")
    try:
        violations = []
        if isinstance(message_file, Path):
            violations += list(check_message_file(message_file))
        if message_file is None and not context.is_repository():
            raise EnforcerError(f"{context.root} is not the top of a Git working tree")
        if isinstance(commit_range, str) and commit_range:
            violations += list(check_range(context, commit_range))
    except EnforcerError as error:
        print(f"{ENFORCER}: {error}", file=sys.stderr)
        return 2
    for violation in violations:
        print(violation.render(ENFORCER))
    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
