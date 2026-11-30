"""The machine tables (specification 00, A5).

    from machines import machine_tables, write_tables

`tools/canon/machines.toml` names the machines that get a generated table of cases. For each,
`machine_tables` writes `tests/tables/machines/<code spelling of the machine>.toml` from the entry
of `canon/state-machines.yaml`: its states, one `[[transition]]` for each transition, and one
`[[refused]]` for each ordered pair of two states that no transition gives. It emits a table and
no test code (O-02-15); the runner of the machine's owner reads it.

It reads `canon/` and the repository's own data file, and nothing outside the repository, so no
table names a commit (00, 7.1, invariant 5). `tools/canon/` is a folder of modules, not a package.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from names import (
    CanonUnreadable,
    Refusal,
    code_spelling,
    find_key_lines,
    join_lines,
    read_file,
    read_member_names,
    read_yaml_list,
    toml_string,
)

MACHINES_TOML = "tools/canon/machines.toml"
STATE_MACHINES_YAML = "canon/state-machines.yaml"
TABLES_DIR = "tests/tables/machines"

_CODE_WRITTEN = re.compile(r"[a-z0-9_]+")


@dataclass(frozen=True)
class MachineRow:
    """One `[[machine]]` of `tools/canon/machines.toml`."""

    machine: str  # the canon's name of the machine
    specification: str  # the number of the specification whose section 6 states it
    step: int  # the build step that builds it
    line: int = 0  # the line of its `machine` key, for the refusals; 0 when unknown


def machine_tables(machines: list[dict[str, Any]], rows: list[MachineRow]) -> dict[str, str]:
    """A5, steps 1 to 5: each row's table, path -> text. Pure.

    `machines` is the list `entries` of `canon/state-machines.yaml`. Raises `Refusal` with every
    line of steps 1 to 3, and then writes nothing."""
    lines: list[str] = []
    tables: dict[str, str] = {}
    for row in rows:
        where = f"{MACHINES_TOML}:{row.line}" if row.line else MACHINES_TOML
        entry = _find_entry(machines, row.machine)
        if entry is None:
            lines.append(f'machines: {where}: no machine "{row.machine}" in {STATE_MACHINES_YAML}')
            continue
        name = str(entry["name"])
        if entry.get("extractors_reading") and not entry.get("ruled_by"):
            lines.append(
                f'machines: {where}: "{name}" is an extractor\'s reading the canon has not'
                " corrected; it gets no table until its rows are"
            )
            continue
        labels = read_member_names(entry.get("states"))
        bad = [label for label in labels if not _CODE_WRITTEN.fullmatch(label)]
        for label in bad:
            lines.append(
                f'machines: {STATE_MACHINES_YAML}: state "{label}" of "{name}" is not written as'
                " the code writes it"
            )
        if bad:
            continue
        path = f"{TABLES_DIR}/{code_spelling(name)}.toml"
        tables[path] = _make_table(path, name, row, labels, entry.get("transitions") or [])
    if lines:
        raise Refusal(lines)
    return tables


def read_rows(text: str) -> list[MachineRow]:
    """The rows of `tools/canon/machines.toml`, each with the line of its `machine` key.

    Raises `CanonUnreadable` when the file does not parse or `machine` is not a list of tables, and
    `Refusal` for a `[[machine]]` that lacks one of its three keys."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        message = f"machines: {MACHINES_TOML}: does not parse: {join_lines(error)}"
        raise CanonUnreadable(message) from error
    tables = data.get("machine", [])
    if not isinstance(tables, list) or not all(isinstance(table, dict) for table in tables):
        raise CanonUnreadable(
            f"machines: {MACHINES_TOML}: does not parse: machine is not a list of"
            " [[machine]] tables"
        )
    found = find_key_lines(text, "machine", "machine")
    rows: list[MachineRow] = []
    refused: list[str] = []
    for index, table in enumerate(tables):
        line = found[index] if index < len(found) else 0
        machine, specification, step = (
            table.get("machine"),
            table.get("specification"),
            table.get("step"),
        )
        if (
            not isinstance(machine, str)
            or not isinstance(specification, str)
            or not isinstance(step, int)
        ):
            refused.append(
                f"machines: {MACHINES_TOML}:{line}: a [[machine]] has the string `machine`, the"
                " string `specification` and the integer `step`"
            )
            continue
        rows.append(MachineRow(machine, specification, step, line))
    if refused:
        raise Refusal(refused)
    return rows


def write_tables(root: Path) -> dict[str, str | None]:
    """The files A5 writes under `root`: each table's text, and None for a file of
    `tests/tables/machines/` that no row names (A5, step 5).

    Raises `Refusal` or `CanonUnreadable`."""
    rows = read_rows(read_file(root, MACHINES_TOML, "machines"))
    entries = read_yaml_list(root / STATE_MACHINES_YAML, STATE_MACHINES_YAML, "machines", "entries")
    machines = [entry for entry in entries if isinstance(entry, dict)]
    written: dict[str, str | None] = dict(machine_tables(machines, rows))
    folder = root / TABLES_DIR
    if folder.is_dir():
        for file in sorted(folder.iterdir()):
            path = f"{TABLES_DIR}/{file.name}"
            if file.is_file() and path not in written:
                written[path] = None
    return written


def _find_entry(machines: list[dict[str, Any]], machine: str) -> dict[str, Any] | None:
    wanted = code_spelling(machine)
    matching = [e for e in machines if code_spelling(str(e.get("name", ""))) == wanted]
    exact = [e for e in matching if e.get("name") == machine]
    return (exact or matching or [None])[0]


def _make_table(
    path: str,
    name: str,
    row: MachineRow,
    labels: list[str],
    transitions: list[dict[str, Any]],
) -> str:
    states = [code_spelling(label) for label in labels]
    out = [
        f"# {path}: generated by ./dev canon pull and ./dev docs from",
        f"# {STATE_MACHINES_YAML}. Never edited by hand.",
        f"machine = {toml_string(name)}",
        f"specification = {toml_string(row.specification)}",
        f"step = {row.step}",
        "states = [" + ", ".join(toml_string(s) for s in states) + "]",
    ]
    given: set[tuple[str, str]] = set()
    for move in transitions:
        source = "" if move.get("from") is None else code_spelling(str(move["from"]))
        target = "" if move.get("to") is None else code_spelling(str(move["to"]))
        given.add((source, target))
        out += ["", "[[transition]]"]
        out.append(f"from = {toml_string(source)}")
        out.append(f"to = {toml_string(target)}")
        for key in ("trigger", "guard", "by", "event"):
            value = move.get(key)
            out.append(f"{key} = {toml_string('' if value is None else str(value))}")
    for source in states:
        for target in states:
            if source != target and (source, target) not in given:
                out += ["", "[[refused]]", f"from = {toml_string(source)}"]
                out.append(f"to = {toml_string(target)}")
    return "\n".join(out) + "\n"
