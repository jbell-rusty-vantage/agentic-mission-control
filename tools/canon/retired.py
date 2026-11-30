"""The retired words: `canon/retired.yaml` (specification 00, 5.9) and `retired-names.toml` (A7).

    from retired import make_retired_yaml, retired_names, write_retired_names

The pull makes `canon/retired.yaml` from the table of section 4 of the naming conventions,
`interviews/sessions/FV-S1/synthesis/NAMING.md`, with `make_retired_yaml` (A3, step 5c). A7 then
reads `canon/retired.yaml` and `tools/canon/retired-readings.toml`, and nothing outside the
repository, and gives `tools/quality/retired-names.toml`, with 02's keys (02, section 5.5).

`tools/canon/` is a folder of modules, not a package. It imports nothing under `src/` or
`packages/`.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from names import CanonUnreadable, Refused

NAMING_MD = "interviews/sessions/FV-S1/synthesis/NAMING.md"
RETIRED_YAML = "canon/retired.yaml"
READINGS_TOML = "tools/canon/retired-readings.toml"
RETIRED_NAMES_TOML = "tools/quality/retired-names.toml"

_ANCHOR = re.compile(r'<a id="([^"]*)"></a>')
_SEPARATOR = re.compile(r"\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?")
_ARTICLE = re.compile(r"(the|a|an)\s+", re.IGNORECASE)
_READING_HEADER = re.compile(r"\s*\[\[\s*reading\s*\]\]")
_WORD_KEY = re.compile(r"\s*word\s*=")
_CELLS = ("retired", "written_instead", "decided_by")
_FAST = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def make_retired_yaml(naming_text: str, path: str = NAMING_MD) -> str:
    """The text of `canon/retired.yaml` (5.9) from the text of NAMING.md: the table from the anchor
    `retired` to the next anchor, one item for each row, in the page's order. Pure.

    A row of other than three cells raises `Refused` with 5.9's line, for every such row."""
    rows: list[dict[str, str]] = []
    refused: list[str] = []
    for number, cells in _table_rows(naming_text, path):
        if len(cells) != len(_CELLS):
            refused.append(
                f"canon pull: {path}:{number}: a row of section 4 has {len(cells)} cells, not 3"
            )
            continue
        rows.append(dict(zip(_CELLS, cells, strict=True)))
    if refused:
        raise Refused(refused)
    body = yaml.dump(
        {"rows": rows},
        Dumper=yaml.SafeDumper,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
        width=4096,
    )
    head = (
        "# canon/retired.yaml: made by ./dev canon pull from the naming conventions, section 4."
        " Never edited by hand."
    )
    return head + "\n" + body


def retired_names(rows: list[dict[str, Any]], readings: list[dict[str, Any]]) -> str:
    """A7: the text of `tools/quality/retired-names.toml`. Pure.

    `rows` is the list `rows` of `canon/retired.yaml`; `readings` is the list `reading` of
    `tools/canon/retired-readings.toml`, each with the `line` of its `word` key where
    `read_readings` gives it. A reading whose word no part of the page gives raises `Refused`
    (A7, step 8)."""
    return _retire(rows, readings)[0]


def retired_notes(rows: list[dict[str, Any]]) -> list[str]:
    """A7, step 3: the line of each part that gives no word. A note stops nothing. Pure."""
    return _parts(rows)[1]


def read_readings(text: str) -> list[dict[str, Any]]:
    """The readings of `tools/canon/retired-readings.toml`, each with the `line` of its `word`."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise CanonUnreadable(f"retired: {READINGS_TOML}: does not parse: {error}") from error
    lines = _word_lines(text)
    readings = []
    for index, reading in enumerate(data.get("reading", [])):
        readings.append({**reading, "line": lines[index] if index < len(lines) else 0})
    return readings


def write_retired_names(root: Path) -> tuple[dict[str, str], list[str]]:
    """A7 under `root`: reads `canon/retired.yaml` and `tools/canon/retired-readings.toml`.

    Returns `{"tools/quality/retired-names.toml": text}` and the notes of step 3. Raises `Refused`
    for step 8, and `CanonUnreadable` for a file that is missing or does not parse."""
    rows = _load_rows(_read(root, RETIRED_YAML))
    readings = read_readings(_read(root, READINGS_TOML))
    text, notes = _retire(rows, readings)
    return {RETIRED_NAMES_TOML: text}, notes


@dataclass
class _Word:
    """One row of the file: a word, and the parts of the page that give it."""

    word: str
    written: str
    parts: list[tuple[str, str]] = field(default_factory=list)  # (the part as written, decided_by)


def _retire(rows: list[dict[str, Any]], readings: list[dict[str, Any]]) -> tuple[str, list[str]]:
    words, notes = _parts(rows)
    by_word = {reading.get("word"): reading for reading in readings}
    refused = [
        f"retired: {READINGS_TOML}{':' + str(reading['line']) if reading.get('line') else ''}:"
        f' no word "{reading.get("word")}" in the naming conventions\' section 4'
        for reading in readings
        if reading.get("word") not in words
    ]
    if refused:
        raise Refused(refused)
    out = [
        f"# {RETIRED_NAMES_TOML}: generated by ./dev canon pull and ./dev docs from",
        f"# {RETIRED_YAML} and {READINGS_TOML}. Never edited by hand.",
    ]
    for entry in words.values():
        reading = by_word.get(entry.word, {})
        match = reading.get("match", "word")
        excepted = list(reading.get("except", []))
        comment = "; ".join(f'"{part}", {decided}' for part, decided in entry.parts)
        out += ["", f"[[retired]]  # {comment}"]
        out.append(f"word = {_toml_string(entry.word)}")
        out.append(f"written = {_toml_string(entry.written)}")
        out.append(f"match = {_toml_string(str(match))}")
        if excepted:
            out.append("except = [" + ", ".join(_toml_string(str(e)) for e in excepted) + "]")
    return "\n".join(out) + "\n", notes


def _parts(rows: list[dict[str, Any]]) -> tuple[dict[str, _Word], list[str]]:
    """A7, steps 1 to 5: every word, in the page's order, and the notes of step 3."""
    words: dict[str, _Word] = {}
    notes: list[str] = []
    for row in rows:
        retired = str(row["retired"])
        written = _first_part(str(row["written_instead"]))
        decided = str(row["decided_by"])
        for part in _split(retired, (", ", "; ")):
            word = _word(part)
            if word is None:
                notes.append(f"retired: note: {part} gives no name; the clean code review holds it")
                continue
            entry = words.setdefault(word, _Word(word, written))
            entry.parts.append((part, decided))
    return words, notes


def _word(part: str) -> str | None:
    """A7, step 2: the part's word, or None where its rest keeps a character of no name (step 3)."""
    rest = _outside_brackets(part).replace("`", "").strip()
    article = _ARTICLE.match(rest)
    if article is not None and article.end() < len(rest):
        rest = rest[article.end() :]
    if not rest or any(not (c.isalnum() or c in " -_") for c in rest):
        return None
    return re.sub(r"[ -]", "_", rest.lower())


def _first_part(written_instead: str) -> str:
    """A7, step 5: the cell up to its first ";" or ".", as written."""
    return re.split(r"[;.]", written_instead, maxsplit=1)[0].strip()


def _split(text: str, separators: tuple[str, ...]) -> list[str]:
    """Split at each separator outside brackets."""
    parts: list[str] = []
    depth, start, i = 0, 0, 0
    while i < len(text):
        char = text[i]
        if char == "(":
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)
        elif depth == 0:
            found = next((s for s in separators if text.startswith(s, i)), None)
            if found is not None:
                parts.append(text[start:i].strip())
                i += len(found)
                start = i
                continue
        i += 1
    parts.append(text[start:].strip())
    return [part for part in parts if part]


def _outside_brackets(text: str) -> str:
    """The text with what stands in brackets (the qualifier) set aside."""
    kept: list[str] = []
    depth = 0
    for char in text:
        if char == "(":
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)
        elif depth == 0:
            kept.append(char)
    return "".join(kept)


def _table_rows(naming_text: str, path: str) -> list[tuple[int, list[str]]]:
    """The rows of the table from the anchor `retired` to the next anchor, each with its line;
    the table's header and separator rows are not rows."""
    lines = naming_text.splitlines()
    start = next((i for i, line in enumerate(lines) if _anchor(line) == "retired"), None)
    if start is None:
        raise Refused([f'canon pull: {path}: no anchor "retired"'])
    rows: list[tuple[int, list[str]]] = []
    header_seen = False
    for index in range(start + 1, len(lines)):
        line = lines[index].strip()
        if _anchor(line) is not None:
            break
        if not line.startswith("|"):
            continue
        if not header_seen:
            header_seen = True
            continue
        if _SEPARATOR.fullmatch(line):
            continue
        rows.append((index + 1, _cells(line)))
    return rows


def _anchor(line: str) -> str | None:
    found = _ANCHOR.search(line)
    return found[1] if found else None


def _cells(line: str) -> list[str]:
    """A table row's cells: split at each `|` outside code ticks, copied as the page writes them."""
    body = line.strip().removeprefix("|")
    if body.endswith("|") and not _in_ticks(body, len(body) - 1):
        body = body[:-1]
    cells: list[str] = []
    current: list[str] = []
    ticked = False
    for char in body:
        if char == "`":
            ticked = not ticked
        if char == "|" and not ticked:
            cells.append("".join(current).strip())
            current = []
            continue
        current.append(char)
    cells.append("".join(current).strip())
    return cells


def _in_ticks(text: str, index: int) -> bool:
    return text[:index].count("`") % 2 == 1


def _toml_string(value: str) -> str:
    """A TOML basic string."""
    escaped = []
    for char in value:
        if char == "\\":
            escaped.append("\\\\")
        elif char == '"':
            escaped.append('\\"')
        elif char == "\n":
            escaped.append("\\n")
        elif char == "\t":
            escaped.append("\\t")
        elif ord(char) < 0x20 or ord(char) == 0x7F:
            escaped.append(f"\\u{ord(char):04x}")
        else:
            escaped.append(char)
    return '"' + "".join(escaped) + '"'


def _word_lines(text: str) -> list[int]:
    """For each `[[reading]]` in order, the line of its `word` key (else of its header)."""
    found: list[int] = []
    in_table = False
    for number, line in enumerate(text.splitlines(), start=1):
        if _READING_HEADER.match(line):
            found.append(number)
            in_table = True
        elif line.lstrip().startswith("["):
            in_table = False
        elif in_table and _WORD_KEY.match(line):
            found[-1] = number
            in_table = False
    return found


def _read(root: Path, path: str) -> str:
    try:
        return (root / path).read_text(encoding="utf-8")
    except FileNotFoundError as error:
        raise CanonUnreadable(f"retired: {path}: missing") from error


def _load_rows(text: str) -> list[dict[str, Any]]:
    try:
        data = yaml.load(text, Loader=_FAST)  # noqa: S506 (a safe loader, libyaml's where present)
    except yaml.YAMLError as error:
        first = str(error).splitlines()[0] if str(error) else type(error).__name__
        raise CanonUnreadable(f"retired: {RETIRED_YAML}: does not parse: {first}") from error
    rows = data.get("rows") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not all(
        isinstance(row, dict) and all(isinstance(row.get(cell), str) for cell in _CELLS)
        for row in rows
    ):
        raise CanonUnreadable(
            f"retired: {RETIRED_YAML}: does not parse: each row has retired, written_instead and"
            " decided_by"
        )
    return rows
