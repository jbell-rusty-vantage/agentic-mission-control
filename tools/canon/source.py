"""The record's check, `canon.source` (specification 00, A2).

`canon/` changes only by `./dev canon pull`, which writes `canon/SOURCE.toml` with the research
workspace's commit, that commit's date and the SHA-256 of each of the twelve files (00, 5.2).
This rule holds the folder to its record: a file that differs from its hash, a listed file that
is missing and a file the record does not list are one line each. It needs no network and no
research workspace, so it runs in `./dev check`, the hook and CI. Standard library only.
"""

from __future__ import annotations

import hashlib
import re
import tomllib
from datetime import datetime
from pathlib import Path

from names import CanonUnreadable, Violation

# The twelve files of canon/ (00, 5.2; C-1): the nine family files and the object names, copied from
# the research workspace, and the two the pull makes from the cards and the naming conventions.
COPIED = (
    "glossary.yaml", "fields.yaml", "state-machines.yaml", "procedures.yaml", "modules.yaml",
    "closed-sets.yaml", "events.yaml", "operations.yaml", "data.yaml", "objects.map.yaml",
)  # fmt: skip
MADE = ("cards.yaml", "retired.yaml")
FILES = COPIED + MADE
RECORD = "SOURCE.toml"
_COMMIT = re.compile(r"[0-9a-f]{40}")
_HASH = re.compile(r"sha256:[0-9a-f]{64}")


def file_hash(path: Path) -> str:
    """The hash of a file's bytes as SOURCE.toml writes it."""
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def is_iso_date(value: object) -> bool:
    """An ISO 8601 date with its offset, as `git show -s --format=%cI` gives it."""
    if not isinstance(value, str):
        return False
    try:
        return datetime.fromisoformat(value).tzinfo is not None
    except ValueError:
        return False


def line(path: str, what: str) -> Violation:
    return Violation(rule="source", path=path, line=None, what=what)


def check_source(root: Path) -> list[Violation]:
    """A2: the lines of `canon.source` for the tree at `root`. Raises CanonUnreadable (exit 2) when
    `canon/SOURCE.toml` does not parse."""
    canon = root / "canon"
    if not canon.is_dir():
        return [line("canon/", "missing; run ./dev canon pull")]
    record = canon / RECORD
    if not record.is_file():
        return [line(f"canon/{RECORD}", "missing; run ./dev canon pull")]
    try:
        data = tomllib.loads(record.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        raise CanonUnreadable(line(f"canon/{RECORD}", f"does not parse: {error}").text()) from error
    found: list[Violation] = []
    where = f"canon/{RECORD}"
    commit = data.get("commit")
    if not (isinstance(commit, str) and _COMMIT.fullmatch(commit)):
        found.append(line(where, "commit is not a commit id of 40 hexadecimal digits"))
    if not is_iso_date(data.get("date")):
        found.append(line(where, "date is not an ISO 8601 date"))
    files = data.get("files")
    if not isinstance(files, dict):
        found.append(line(where, "files is not a table of file names to hashes"))
        files = {}
    for name in sorted(set(files) - set(FILES)):
        found.append(line(where, f"{name} is not a file of the canon"))
    for name in FILES:
        if name not in files:
            found.append(line(where, f"files lacks {name}, a file of the canon"))
            continue
        path = canon / name
        if not path.is_file():
            found.append(line(f"canon/{name}", f"listed in canon/{RECORD} and missing"))
        elif not (isinstance(files[name], str) and _HASH.fullmatch(files[name])) or (
            file_hash(path) != files[name]
        ):
            found.append(
                line(
                    f"canon/{name}",
                    f"its SHA-256 is not the one canon/{RECORD} records; "
                    "canon/ changes only by ./dev canon pull",
                )
            )
    for path in sorted(p for p in canon.rglob("*") if p.is_file()):
        relative = path.relative_to(canon).as_posix()
        if relative != RECORD and relative not in files:
            found.append(line(f"canon/{relative}", f"canon/{RECORD} does not list this file"))
    return found
