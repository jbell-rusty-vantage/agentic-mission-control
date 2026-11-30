"""The reason for an id: `./dev why <id>` and `./dev why --page <path>` (specification 00, A4, 5.6).

    python -X utf8 tools/canon/why.py FV-D175
    python -X utf8 tools/canon/why.py --page docs/provenance.md

Refactored in place from `show` of `docs/tools/trace.py` (C-16): its readers of an answers file
and of a decisions table are kept, here, and they now resolve the forms of id of 5.6 from
`DEV_SPECS_DIR` (the folder `specs` of the specifications' workspace) and from
`<DEV_SPECS_DIR>/../sessions/FV-S1/`, and from nothing else (R-00-29); with `--page`, also from the
page it is given. It writes nothing. It prints a row as it stands, cell by cell after its column's
name where the row is a table row, and never rewords it.

Standard library only, so it runs under any Python 3.12 or later, without the project's
environment. `tools/canon/` is a folder of modules, not a package; this module imports nothing
under `src/` or `packages/`.

Exit codes (00, 12.2): 0 a row was found (or, with `--page`, every id resolves); 1 no row, no form
of id, a bare id refused, or an id of the page that does not resolve; 2 `DEV_SPECS_DIR` unset or not
a folder, or a file it reads is missing or unreadable.
"""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path

LIMIT = 6000  # 00, 14.6: at most 6,000 characters for one id, all its rows together

FAMILIES = ("EX", "SG", "SN", "TO", "CP", "EH", "RT", "EM", "PG", "KS", "LV", "OF", "RQ")
_KK = r"(?:\d{2}|K\d+)"
_RULING = r"[A-Z][A-Z0-9]*-[A-Z0-9]+"
_QUESTION = rf"(?:{'|'.join(FAMILIES)})-[A-Z]?\d+"
_SHARD = r"[A-Z]{1,2}[0-9]{0,2}-[DR]\d+"

# A4 step 1: the forms that resolve, tried in this order; the first that matches the whole id wins.
# The refusals (a bare AC-<n> or A<n>, a bare D-<n>) are tried after the synthesis's rulings and
# before the questions, as A4 orders them.
RESOLVING: tuple[tuple[str, str], ...] = (
    ("decision", r"FV-D\d+"),
    ("statement", r"ST-\d+"),
    ("directive", r"SD-\d+"),
    ("issue", r"MCB-\d+"),
    ("requirement", rf"R-{_KK}-\d+"),
    ("open item", rf"O-{_KK}-\d+"),
    ("criterion", rf"{_KK}:AC-\d+"),
    ("algorithm", rf"{_KK}:A\d+"),
    ("specification ruling", rf"{_KK}:{_RULING}"),
    ("ruling", _SHARD),
    ("question", _QUESTION),
)
_WHOLE = {form: re.compile(rf"^{pattern}$") for form, pattern in RESOLVING}
BARE_CRITERION = re.compile(r"^AC-\d+$")
BARE_ALGORITHM = re.compile(r"^A\d+$")
BARE_DECISION = re.compile(r"^D-\d+$")
# --page: every id of a form that resolves, found anywhere in a line (A4, page_ids).
PAGE_ID = re.compile(
    r"(?<![\w:-])(" + "|".join(pattern for _, pattern in RESOLVING) + r")(?![\w-])"
)

ANCHOR = re.compile(r'^\s*<a id="([^"]+)"></a>\s*$')
HEADING = re.compile(r"^(#{1,6})\s")
FENCE = re.compile(r"^\s*(```|~~~)")
SEPARATOR_CELL = re.compile(r"^:?-{3,}:?$")
CRITERION_START = re.compile(r"^\*\*AC-\d+\.")
RULING_START = re.compile(rf"^\*\*{_RULING}\.")


@dataclass(frozen=True)
class Found:
    """One row an id names (00, 7.1)."""

    id: str
    form: str  # decision, statement, directive, question, ruling, requirement, ...
    path: str  # relative to the specifications' workspace
    anchor: str  # "" where the file has no anchor before the row (an issue's file)
    line: int
    text: str  # the row as it stands; the last row of a cut output: its printed part, the cut line

    def first_line(self) -> str:
        where = f"{self.path}#{self.anchor}" if self.anchor else self.path
        return f"{self.id}  {self.form}  {where}  line {self.line}"

    def printed(self) -> str:
        return f"{self.first_line()}\n{self.text}\n" if self.text else f"{self.first_line()}\n"


class Refused(Exception):
    """An id of no form, or a bare id 5.6 refuses: exit 1 with these lines."""

    def __init__(self, lines: list[str]) -> None:
        super().__init__("\n".join(lines))
        self.lines = lines


class Unreadable(Exception):
    """`DEV_SPECS_DIR` unset or not a folder, or a file `why` reads is missing: exit 2."""


# ------------------------------------------------------------------------------------ reading


@dataclass(frozen=True, eq=False)  # one object per file (read_doc caches it): hashed by identity
class Doc:
    """One Markdown file, read once: its lines, and outside code fences its anchors and headings."""

    path: str  # relative to the specifications' workspace
    lines: tuple[str, ...]
    fenced: tuple[bool, ...]  # True for a line inside (or opening or closing) a code fence

    def anchor_at(self, index: int) -> str | None:
        if self.fenced[index]:
            return None
        match = ANCHOR.match(self.lines[index])
        return match.group(1) if match else None

    def heading_level(self, index: int) -> int:
        if self.fenced[index]:
            return 0
        match = HEADING.match(self.lines[index])
        return len(match.group(1)) if match else 0

    def anchor_before(self, index: int) -> str:
        for i in range(index, -1, -1):
            anchor = self.anchor_at(i)
            if anchor:
                return anchor
        return ""

    def under_anchor(self, anchor: str) -> range:
        """The lines from an anchor to the next heading of its heading's level or above."""

        start = next((i for i in range(len(self.lines)) if self.anchor_at(i) == anchor), None)
        if start is None:
            return range(0)
        level, i = 0, start + 1
        while i < len(self.lines):
            if level == 0 and self.heading_level(i):
                level = self.heading_level(i)
            elif level and 0 < self.heading_level(i) <= level:
                break
            i += 1
        return range(start, i)

    def section(self, number: int) -> range:
        """A specification's numbered section: from `## <number>. ` to the next `## ` heading."""

        heading = re.compile(rf"^##\s+{number}\.\s")
        start = next(
            (
                i
                for i in range(len(self.lines))
                if self.heading_level(i) == 2 and heading.match(self.lines[i])
            ),
            None,
        )
        if start is None:
            return range(0)
        end = next(
            (i for i in range(start + 1, len(self.lines)) if 0 < self.heading_level(i) <= 2),
            len(self.lines),
        )
        return range(start, end)


@cache
def read_doc(path: Path, rel: str) -> Doc:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise Unreadable(f"why: {rel} is missing") from None
    except (OSError, UnicodeDecodeError) as error:
        raise Unreadable(f"why: {rel} cannot be read ({error.__class__.__name__})") from None
    lines = text.replace("\r\n", "\n").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    fenced: list[bool] = []
    inside = False
    for line in lines:
        if FENCE.match(line):
            fenced.append(True)
            inside = not inside
        else:
            fenced.append(inside)
    return Doc(rel, tuple(lines), tuple(fenced))


def table_cells(line: str) -> list[str]:
    """A table row's cells: split at `|` outside code ticks and not escaped (A4 step 2)."""

    text = line.strip().removeprefix("|")
    if text.endswith("|") and not text.endswith("\\|"):
        text = text[:-1]
    cells = _split(text, ticks=True)
    return cells if cells is not None else _split(text, ticks=False) or [text.strip()]


def _split(text: str, ticks: bool) -> list[str] | None:
    cells: list[str] = []
    current: list[str] = []
    tick = 0  # the length of the run of backticks that opened the code span we are in
    i = 0
    while i < len(text):
        char = text[i]
        if char == "\\" and i + 1 < len(text):
            current.append(text[i : i + 2])
            i += 2
            continue
        if char == "`" and ticks:
            j = i
            while j < len(text) and text[j] == "`":
                j += 1
            run = j - i
            tick = run if tick == 0 else (0 if tick == run else tick)
            current.append(text[i:j])
            i = j
            continue
        if char == "|" and tick == 0:
            cells.append("".join(current).strip())
            current = []
        else:
            current.append(char)
        i += 1
    if tick:
        return None  # a code tick that never closes: read the row as plain cells instead
    cells.append("".join(current).strip())
    return cells


def is_table_line(line: str) -> bool:
    return line.lstrip().startswith("|")


def is_separator(line: str) -> bool:
    cells = table_cells(line)
    return bool(cells) and all(SEPARATOR_CELL.match(cell.replace(" ", "")) for cell in cells)


@dataclass(frozen=True)
class Row:
    index: int  # 0-based line index
    header: tuple[str, ...]
    cells: tuple[str, ...]


@cache
def table_rows(doc: Doc, lines: range) -> tuple[Row, ...]:
    """The rows of every table in the lines, each with its table's header: today's decision-row
    reader, made general (a header is the line above a separator, and holds to the table's end)."""

    rows: list[Row] = []
    header: tuple[str, ...] = ()
    indexes = list(lines)
    for position, i in enumerate(indexes):
        line = doc.lines[i]
        if doc.fenced[i] or not is_table_line(line):
            header = ()
            continue
        following = indexes[position + 1] if position + 1 < len(indexes) else None
        if following is not None and is_separator(doc.lines[following]) and not is_separator(line):
            header = tuple(table_cells(line))
            continue
        if is_separator(line) or not header:
            continue
        rows.append(Row(i, header, tuple(table_cells(line))))
    return tuple(rows)


def bare(cell: str) -> str:
    return cell.replace("*", "").strip()


def names_word(ident: str, text: str) -> bool:
    return re.search(rf"(?<![\w-]){re.escape(ident)}(?![\w])", text) is not None


def row_text(row: Row, ident: str) -> str:
    """Each cell after its column's name; the first cell is left out when it is the id itself,
    which the first line already names."""

    header = list(row.header)
    cells = list(row.cells) + [""] * (len(header) - len(row.cells))
    lines: list[str] = []
    for position, cell in enumerate(cells):
        if position == 0 and bare(cell) == ident:
            continue
        name = header[position] if position < len(header) else ""
        if not name:
            lines.append(cell)
        else:
            lines.append(f"{name}: {cell}" if cell else f"{name}:")
    return "\n".join(lines)


def block(doc: Doc, start: int, stop: re.Pattern[str] | None, end: int) -> str:
    """The lines from `start` to the next block's start, heading or anchor, less trailing blanks."""

    lines = [doc.lines[start]]
    for i in range(start + 1, end):
        if not doc.fenced[i] and (
            doc.heading_level(i)
            or doc.anchor_at(i)
            or (stop is not None and stop.match(doc.lines[i]))
        ):
            break
        lines.append(doc.lines[i])
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


# --------------------------------------------------------------------------------- the forms


@dataclass(frozen=True)
class Places:
    """The two places `why` reads (5.6): the specifications, and the session files beside them."""

    specs: Path
    workspace: Path
    sessions: Path

    def doc(self, path: Path) -> Doc:
        return read_doc(path, path.relative_to(self.workspace).as_posix())

    def answers(self) -> Doc:
        return self.doc(self.sessions / "ANSWERS.md")

    def specification(self, kk: str) -> Doc | None:
        folder, stem = (self.specs / "ks", kk) if kk.startswith("K") else (self.specs / "mc", kk)
        found = sorted(p for p in folder.glob(f"{stem}-*.md") if p.is_file())
        return self.doc(found[0]) if found else None


def found_row(ident: str, form: str, doc: Doc, row: Row) -> Found:
    return Found(
        ident, form, doc.path, doc.anchor_before(row.index), row.index + 1, row_text(row, ident)
    )


def decision(places: Places, ident: str) -> list[Found]:
    answers = places.answers()
    rows = [
        found_row(ident, "decision", answers, row)
        for row in table_rows(answers, answers.under_anchor("decisions"))
        if bare(row.cells[0]) == ident
    ]
    superseded = [
        found_row(ident, "superseded", answers, row)
        for row in table_rows(answers, answers.under_anchor("superseded"))
        if any(names_word(ident, cell) for cell in row.cells[:2])
    ]
    if rows and not superseded:
        last = rows[-1]
        rows[-1] = replace(
            last, text=f"{last.text}\nSuperseded: no row of #superseded names {ident}"
        )
    return rows + superseded


def statement(places: Places, ident: str) -> list[Found]:
    answers = places.answers()
    lines = answers.under_anchor("statements")
    for i in lines:
        if not answers.fenced[i] and answers.lines[i].startswith(f"**{ident} ("):
            paragraph = [answers.lines[i]]
            for j in range(i + 1, lines.stop):
                if not answers.lines[j].strip():
                    break
                paragraph.append(answers.lines[j])
            return [
                Found(ident, "statement", answers.path, "statements", i + 1, "\n".join(paragraph))
            ]
    return []


def directive(places: Places, ident: str) -> list[Found]:
    register = places.doc(places.sessions / "DIRECTIVES.md")
    return [
        found_row(ident, "directive", register, row)
        for row in table_rows(register, register.under_anchor("register"))
        if bare(row.cells[0]) == ident
    ]


def issue(places: Places, ident: str) -> list[Found]:
    found: list[Found] = []
    for path in sorted((places.specs / "issues").glob(f"*/{ident}-*.md")):
        doc = places.doc(path)
        text = "\n".join(doc.lines).rstrip()
        found.append(Found(ident, "issue", doc.path, doc.anchor_before(0), 1, text))
    return found


def requirement(places: Places, ident: str) -> list[Found]:
    spec = places.specification(ident.split("-")[1])
    if spec is None:
        return []
    return [
        Found(ident, "requirement", spec.path, spec.anchor_before(i), i + 1, spec.lines[i])
        for i in range(len(spec.lines))
        if not spec.fenced[i] and spec.lines[i].startswith(f"- **{ident}**")
    ]


def open_item(places: Places, ident: str) -> list[Found]:
    spec = places.specification(ident.split("-")[1])
    if spec is None:
        return []
    return [
        found_row(ident, "open item", spec, row)
        for row in table_rows(spec, spec.section(19))
        if bare(row.cells[0]) == ident
    ]


def criterion(places: Places, ident: str) -> list[Found]:
    kk, own = ident.split(":", 1)
    spec = places.specification(kk)
    if spec is None:
        return []
    lines = spec.section(18)
    return [
        Found(
            ident,
            "criterion",
            spec.path,
            spec.anchor_before(i),
            i + 1,
            block(spec, i, CRITERION_START, lines.stop),
        )
        for i in lines
        if not spec.fenced[i] and spec.lines[i].startswith(f"**{own}.")
    ]


def algorithm(places: Places, ident: str) -> list[Found]:
    kk, own = ident.split(":", 1)
    spec = places.specification(kk)
    if spec is None:
        return []
    anchor = own.lower()
    start = next((i for i in range(len(spec.lines)) if spec.anchor_at(i) == anchor), None)
    if start is None:
        return []
    first = start + 1
    while first < len(spec.lines) and not spec.lines[first].strip():
        first += 1
    end = next((i for i in range(first, len(spec.lines)) if spec.anchor_at(i)), len(spec.lines))
    lines = list(spec.lines[first:end])
    while lines and not lines[-1].strip():
        lines.pop()
    return [Found(ident, "algorithm", spec.path, anchor, first + 1, "\n".join(lines))]


def specification_ruling(places: Places, ident: str) -> list[Found]:
    kk, own = ident.split(":", 1)
    spec = places.specification(kk)
    if spec is None:
        return []
    lines = spec.section(3)
    found = [
        replace(found_row(own, "ruling", spec, row), id=ident)
        for row in table_rows(spec, lines)
        if bare(row.cells[0]) == own
    ]
    found += [
        Found(
            ident,
            "ruling",
            spec.path,
            spec.anchor_before(i),
            i + 1,
            block(spec, i, RULING_START, lines.stop),
        )
        for i in lines
        if not spec.fenced[i] and spec.lines[i].startswith(f"**{own}.")
    ]
    return sorted(found, key=lambda f: f.line)


def synthesis_ruling(places: Places, ident: str) -> list[Found]:
    rulings = places.doc(places.sessions / "synthesis" / "RULINGS.md")
    return [
        found_row(ident, "ruling", rulings, row)
        for row in table_rows(rulings, range(len(rulings.lines)))
        if names_word(ident, row.cells[0])
    ]


def covers(ident: str, text: str) -> bool:
    """A range of the question's family that holds it: `EX-1 to EX-50` or `EX-1..EX-50`."""

    family, number = ident.split("-", 1)
    letter, digits = (number[0], number[1:]) if number[0].isalpha() else ("", number)
    pattern = rf"(?<![\w-]){family}-{letter}(\d+)\s*(?:to|\.\.)\s*{family}-{letter}(\d+)(?![\w])"
    return any(int(a) <= int(digits) <= int(b) for a, b in re.findall(pattern, text))


def question(places: Places, ident: str) -> list[Found]:
    sources = sorted(places.sessions.glob("*-PROPOSAL.md"))
    final = places.sessions / "FINAL-QUESTIONS.md"
    if final.is_file():
        sources.append(final)
    found: list[Found] = []
    begins = re.compile(rf"^{re.escape(ident)}(?![\w])")
    for path in sources:
        doc = places.doc(path)
        found += [
            found_row(ident, "question", doc, row)
            for row in table_rows(doc, range(len(doc.lines)))
            if begins.match(row.cells[0].lstrip("*[ "))
        ]
    answers = places.answers()
    for row in table_rows(answers, answers.under_anchor("decisions")):
        line = answers.lines[row.index]
        if names_word(ident, line) or covers(ident, line):
            own = bare(row.cells[0])
            found.append(found_row(own, "decision", answers, row))
    return found


READERS = {
    "decision": decision,
    "statement": statement,
    "directive": directive,
    "issue": issue,
    "requirement": requirement,
    "open item": open_item,
    "criterion": criterion,
    "algorithm": algorithm,
    "specification ruling": specification_ruling,
    "ruling": synthesis_ruling,
    "question": question,
}


def form_of(ident: str) -> str:
    """The form of a whole id (A4 step 1), or `Refused` with the lines of 5.6."""

    for form, _ in RESOLVING:
        if form == "question":
            break
        if _WHOLE[form].match(ident):
            return form
    if BARE_CRITERION.match(ident):
        raise Refused([f"why: {ident} names a criterion of a specification; write it <kk>:{ident}"])
    if BARE_ALGORITHM.match(ident):
        raise Refused(
            [f"why: {ident} names an algorithm of a specification; write it <kk>:{ident}"]
        )
    if BARE_DECISION.match(ident):
        raise Refused(
            [
                f"why: {ident} is read with its session; name the session beside it, "
                f'as law 8 writes "VER-S1, {ident}"'
            ]
        )
    if _WHOLE["question"].match(ident):
        return "question"
    raise Refused(
        [
            f"why: {ident} is no form of id that ./dev why reads; write a ruling <kk>:{ident}",
            f"why: a question's family is one of {', '.join(FAMILIES)}",
        ]
    )


def places_of(specs_dir: Path) -> Places:
    if not specs_dir.is_dir():
        raise Unreadable("why: DEV_SPECS_DIR is not set")
    workspace = specs_dir.absolute().parent
    return Places(
        workspace / specs_dir.absolute().name, workspace, workspace / "sessions" / "FV-S1"
    )


def why(id_: str, specs_dir: Path, limit: int = LIMIT) -> list[Found]:
    """The rows an id names (A4), within `limit` characters in all; [] when nothing resolves.

    Raises `Refused` for an id of no form or a bare id 5.6 refuses (exit 1), and `Unreadable`
    when `specs_dir` is not a folder or a file it reads is missing (exit 2)."""

    places = places_of(specs_dir)
    ident = id_.strip()
    return cut(READERS[form_of(ident)](places, ident), limit)


def cut(rows: list[Found], limit: int) -> list[Found]:
    """A4 step 5: stop at `limit` characters in all, the cut line among them, and name the first
    row not printed in full. The cut falls at a line's end when that loses little."""

    total = sum(len(row.printed()) for row in rows)
    if total <= limit:
        return rows
    # Room for the cut line at its longest: no count it names exceeds the whole output.
    longest = max(len(row.path) + len(str(row.line)) for row in rows)
    budget = limit - len(f"[cut: {total} more characters; read , line ]\n") - longest
    kept: list[Found] = []
    used = 0
    for row in rows:
        printed = row.printed()
        if used + len(printed) <= budget:
            kept.append(row)
            used += len(printed)
            continue
        # The first row not printed in full: as many of its lines as fit, or of its characters
        # when a line's end would lose too much, and then the cut line.
        head = len(row.first_line()) + 1
        body = row.text[: max(budget - used - head - 1, 0)]
        newline = max(body.rfind("\n"), 0)  # 0: at the row's own start, after the rows before it
        if len(body) - newline <= 1000:
            body = body[:newline]
        body = body.rstrip("\n")
        shown = used + (head + len(body) + 1 if body else 0)
        line = f"[cut: {total - shown} more characters; read {row.path}, line {row.line}]"
        if body:
            kept.append(replace(row, text=f"{body}\n{line}"))
        elif kept:
            last = kept[-1]
            kept[-1] = replace(last, text=f"{last.text}\n{line}" if last.text else line)
        else:
            kept.append(replace(row, text=line))
        return kept
    return kept  # pragma: no cover: the rows that fit are fewer than all of them


# ----------------------------------------------------------------------------------- the page


def page_ids(page: Path, specs_dir: Path) -> list[str]:
    """`--page`: one line for each id of a form of 5.6 the page names that does not resolve."""

    places_of(specs_dir)
    try:
        text = page.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise Unreadable(f"why: {page.as_posix()} is missing") from None
    except (OSError, UnicodeDecodeError) as error:
        raise Unreadable(
            f"why: {page.as_posix()} cannot be read ({error.__class__.__name__})"
        ) from None
    resolved: dict[str, bool] = {}
    lines: list[str] = []
    for number, line in enumerate(text.replace("\r\n", "\n").split("\n"), start=1):
        for ident in dict.fromkeys(match.group(1) for match in PAGE_ID.finditer(line)):
            if ident not in resolved:
                try:
                    resolved[ident] = bool(why(ident, specs_dir))
                except Refused:
                    resolved[ident] = False
            if not resolved[ident]:
                lines.append(f"why: {page.as_posix()}:{number}: {ident} does not resolve")
    return lines


# ----------------------------------------------------------------------------------- the entry

USAGE = "why: usage: ./dev why <id> | ./dev why --page <path>"


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace", newline="\n")  # the same bytes anywhere
    if len(args) == 2 and args[0] == "--page":
        page: Path | None = Path(args[1])
    elif len(args) == 1 and not args[0].startswith("-"):
        page = None
    else:
        print(USAGE)
        return 2
    specs = os.environ.get("DEV_SPECS_DIR", "").strip()
    if not specs:
        print("why: DEV_SPECS_DIR is not set")
        return 2
    try:
        if page is not None:
            lines = page_ids(page, Path(specs))
            for line in lines:
                print(line)
            return 1 if lines else 0
        found = why(args[0], Path(specs))
    except Refused as refusal:
        for line in refusal.lines:
            print(line)
        return 1
    except Unreadable as error:
        print(error)
        return 2
    if not found:
        print(f"why: {args[0].strip()} does not resolve")
        return 1
    sys.stdout.write("".join(row.printed() for row in found))
    return 0


if __name__ == "__main__":
    sys.exit(main())
