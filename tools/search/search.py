#!/usr/bin/env python3
"""Search the Mission Control documents and the rows of the canon (`./dev search`; 02, 7.4).

Corpus (relative to the repository root, or to --root), as 02's 7.4 lists it and, since MCB-16, the
feature maps (02's build questions, entry 67): every Markdown file
of `docs/` (the code map `docs/CODE-MAP.md` and the handoff page `docs/HANDOFF.md` among them) but
the generated operation pages of `docs/operations/` (`NOT_SEARCHED`),
every Markdown file of `features/` (the feature maps; MCB-16), every `AGENTS.md` of the tree (the
root guide among them; fixtures and environments are not read), the runnable top-level pytest
nodes of tests/acceptance/test_*.py, one entry for each row of each of the nine family files of
canon/ (00, section 7.3), and, when
`DEV_SPECS_DIR` names the specifications' folder `specs`, each specification `mc/<key>.md`, shown
as `specs/mc/<key>.md`.

Every entry is ranked with BM25 over weighted fields: title, aliases, questions, tags,
description, headings and body. camelCase identifiers are also split into words. A canon row's
path is `canon/<file>#<name>` (`canon/fields.yaml#<object> . <name>` for a field); its result ends
with the line `Decided by: <ids>`, each of which `./dev why` opens. A line of a canon row is shown
as `L<n>:`, its line in the file, only where that line is known.

Its index (7.4: `./dev docs` "rebuilds its index"; 02's build questions, entry 49) is
`.generated/search-index.json` under the root, untracked, written by `./dev docs` through
`write_index`: every entry with its tokenized fields, the BM25 statistics of the whole corpus, and
what it was built from: the SHA-256 of each source file (by the path it is shown as), the
specifications' folder of `DEV_SPECS_DIR`, and the SHA-256 of this file and of
`tools/canon/names.py`. The search reads it only while it is fresh: the same source files, each
with the same bytes, the same `DEV_SPECS_DIR` and the same code. Otherwise, or where it is missing
or does not parse, the documents are read and ranked in memory, so a result is never stale; both
ways give the same results (`tests/checks/test_search_index.py`).

The documents need only the standard library; the canon's rows need PyYAML, so run it in the
repository environment: `uv run --no-sync python -X utf8 tools/search/search.py <words>`.

Usage:
  python tools/search/search.py "urgent stop fence"
  python tools/search/search.py "blob states" --limit 5 --json
  python tools/search/search.py "waiting list" --type Specification
  python tools/search/search.py --list-types

Its cases of known questions are `tools/search/cases/questions.yaml`, run by the one check
`tests/checks/test_search_cases.py` when a navigation source changes (R-02-64).
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import math
import os
import re
import sys
from collections import Counter
from dataclasses import asdict, dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools" / "canon"))

from names import (  # noqa: E402 (tools/canon is a folder of modules, not a package)
    FAMILY_FILES,
    CanonUnreadable,
    read_member_names,
    read_yaml,
    take_list,
)

DOCUMENTS = "docs"
FEATURES = "features"  # the feature maps (MCB-16): where a feature lives and how it is driven
# The operation pages `./dev docs` writes from the specs (U17) restate each spec once for every
# operation and example, so they outrank the code map on design questions (the case "how does a
# manifest YAML compile..." of `cases/questions.yaml`). The canon's rows already index the
# operations; the pages are read in the repository, not searched.
NOT_SEARCHED = ("docs/operations/",)
INDEX = Path(".generated") / "search-index.json"  # under the root; untracked, as `.generated/` is
INDEX_FORMAT = 1
# The code an index was built by: an index another version of it wrote is not fresh.
BUILDERS = (Path(__file__).resolve(), REPO_ROOT / "tools" / "canon" / "names.py")
# The folders a walk for `AGENTS.md` does not enter: Git's, the environments, the caches, and the
# data a test reads (a fixture's guide is not this repository's).
GUIDE_SKIP_NAMES = {
    ".git",
    ".venv",
    "node_modules",
    "__pycache__",
    ".claude",
    ".generated",
    ".scratch",
    "fixtures",
    "data",
    "enforcers",
}
SPECIFICATIONS = "mc"  # under DEV_SPECS_DIR: the assembled specifications, `mc/<key>.md`

# The type each row of the nine family files of canon/ is given (00, section 7.3), one for each
# file of names.FAMILY_FILES, in its order; only these nine of the twelve files give rows.
ROW_TYPES = (
    "term",
    "contract field",
    "state machine",
    "procedure",
    "module",
    "closed set",
    "event",
    "operation",
    "table or function",
)
CANON_FAMILIES = dict(zip(FAMILY_FILES, ROW_TYPES, strict=True))
# A row's description: the first of these keys the row has (00, section 7.3).
DESCRIPTION_KEYS = ("meaning", "purpose", "members", "states")


def find_guides(root: Path) -> list[Path]:
    """Every `AGENTS.md` of the tree, the root guide among them, outside GUIDE_SKIP_NAMES."""
    found: list[Path] = []
    for folder, names, files in os.walk(root):
        names[:] = sorted(n for n in names if n not in GUIDE_SKIP_NAMES)
        if "AGENTS.md" in files:
            found.append(Path(folder) / "AGENTS.md")
    return sorted(found)


def find_specifications_folder() -> str:
    """The folder `DEV_SPECS_DIR` names, resolved; "" while it is unset."""
    specs = os.environ.get("DEV_SPECS_DIR", "").strip()
    return str(Path(specs).resolve()) if specs else ""


def find_specifications() -> list[Path]:
    """The assembled specifications, `mc/<key>.md` of DEV_SPECS_DIR; none while it is unset."""
    specs = find_specifications_folder()
    folder = Path(specs) / SPECIFICATIONS if specs else None
    return sorted(folder.glob("*.md")) if folder and folder.is_dir() else []


@dataclass(frozen=True)
class Source:
    """A file the corpus is read from: `document` (of `docs/`, or a guide), `specification` or
    `canon` (a family file), by the path it is shown as."""

    kind: str
    shown: str
    file: Path


def find_sources(root: Path) -> list[Source]:
    """Every file of 7.4's list, in the order the corpus reads them: the documents of `docs/` and
    the guides by path, the specifications, then the family files of canon/ present."""
    found = {f.relative_to(root).as_posix(): f for f in find_guides(root)}
    for folder in (root / DOCUMENTS, root / FEATURES):
        if folder.is_dir():
            found |= {
                f.relative_to(root).as_posix(): f
                for f in folder.rglob("*.md")
                if not f.relative_to(root).as_posix().startswith(NOT_SEARCHED)
            }
    sources = [Source("document", rel, found[rel]) for rel in sorted(found)]
    sources += [
        Source("specification", f"specs/{SPECIFICATIONS}/{file.name}", file)
        for file in find_specifications()
    ]
    sources += [
        Source("acceptance", file.relative_to(root).as_posix(), file)
        for file in sorted((root / "tests" / "acceptance").glob("test_*.py"))
    ]
    canon = root / "canon"
    sources += [
        Source("canon", f"canon/{name}", canon / name)
        for name in CANON_FAMILIES
        if (canon / name).is_file()
    ]
    return sources


FIELD_WEIGHTS = {
    "title": 4,
    "aliases": 5,
    "questions": 4,
    "tags": 3,
    "description": 2,
    "headings": 2,
    "body": 1,
}
CAMEL_SPLIT = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*")
TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_]+")
STOP = {
    "the",
    "and",
    "for",
    "that",
    "with",
    "this",
    "from",
    "are",
    "its",
    "not",
    "one",
    "into",
    "each",
    "than",
    "then",
    "when",
    "what",
    "which",
    "where",
    "how",
    "does",
    "can",
    "has",
    "have",
    "was",
    "were",
    "they",
    "their",
    "any",
    "all",
    "but",
    "use",
}


@dataclass
class Doc:
    path: str
    doc_type: str
    title: str
    description: str
    tags: list[str]
    fields: dict[str, list[str]]
    lines: list[str] = field(default_factory=list)
    # The file line of lines[0], less one: 0 for a document, the line of `words:` for a canon row;
    # None where that line is not known, and its lines are shown without a line number.
    line_base: int | None = 0
    # A canon row's `decided_by`; None for a document.
    ids: list[str] | None = None


@cache
def stem_token(token: str) -> str:
    for suffix in ("ations", "ation", "ings", "ing", "ies", "ers", "ed", "es", "s"):
        if token.endswith(suffix) and len(token) - len(suffix) >= 3:
            return token[: -len(suffix)]
    return token


def tokenize(text: str) -> list[str]:
    lowered = text.lower()
    tokens = TOKEN_RE.findall(lowered)
    # Keep issue and decision identifiers distinguishable (MCB-19, FV-D110, SD-89).
    tokens.extend(re.findall(r"\b[a-z]+-[a-z]?\d+\b", lowered))
    for word in WORD_RE.findall(text):
        parts = CAMEL_SPLIT.split(word)
        if len(parts) > 1:
            tokens.extend(p.lower() for p in parts if len(p) > 1)
    return [stem_token(t) for t in tokens if t not in STOP and len(t) > 1]


def split_frontmatter(text: str) -> tuple[dict[str, str], str]:
    text = text.replace("\r\n", "\n")
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---\n", 4)
    if end == -1:
        return {}, text
    meta: dict[str, str] = {}
    key = ""
    for line in text[4:end].splitlines():
        if ":" in line and not line.startswith(" "):
            key, _, value = line.partition(":")
            key = key.strip()
            meta[key] = value.strip().strip("'\"")
        elif key and line.lstrip().startswith("- "):
            # block list item: joined onto the key (read back by parse_tags and the questions split)
            item = line.lstrip()[2:].strip().strip("'\"")
            meta[key] = (meta[key] + " | " if meta[key] else "") + item
    return meta, text[end + 5 :]


def parse_tags(raw: str) -> list[str]:
    raw = raw.strip()
    if raw.startswith("[") and raw.endswith("]"):
        raw = raw[1:-1]
    return [t.strip().strip("'\"") for t in raw.split(",") if t.strip()]


def find_first_heading(body: str) -> str:
    for line in body.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return ""


def find_first_paragraph(body: str) -> str:
    paragraph: list[str] = []
    seen_heading = False
    for line in body.splitlines():
        if line.startswith("#"):
            if paragraph:
                break
            seen_heading = True
            continue
        if line.strip() == "":
            if paragraph:
                break
            continue
        if seen_heading or not paragraph:
            paragraph.append(line.strip())
    return " ".join(paragraph)[:240]


PASSAGE_HEADING = re.compile(r"^#{2,3} ")
FENCE = "```"


@dataclass
class Passage:
    heading: str  # the `##` or `###` heading it begins with; "" for the text before the first
    start: int  # the file line of its first line, less one
    lines: list[str]


def split_passages(lines: list[str], offset: int) -> list[Passage]:
    """A document's passages: the text before its first `##` or `###` heading, then one passage
    from each such heading to the next; a `#` inside a fenced block is not a heading. 7.4: the
    search "prints the best passages"; a long document ranked whole is buried under short ones."""
    passages = [Passage("", offset, [])]
    fenced = False
    for n, line in enumerate(lines):
        if line.lstrip().startswith(FENCE):
            fenced = not fenced
        if not fenced and PASSAGE_HEADING.match(line):
            passages.append(Passage(line.lstrip("#").strip(), offset + n, []))
        passages[-1].lines.append(line.rstrip())
    return [p for p in passages if any(line.strip() for line in p.lines)]


def make_docs(path: Path, rel: str, text: str, default_type: str) -> list[Doc]:
    """One entry for each passage of a document; each carries the document's title, type and
    front matter, so that a question about the document finds its best passage."""
    meta, body = split_frontmatter(text)
    title = meta.get("title") or find_first_heading(body) or path.stem
    description = meta.get("description") or find_first_paragraph(body)
    tags = parse_tags(meta.get("tags", ""))
    aliases = parse_tags(meta.get("aliases", ""))
    questions = [q.strip() for q in meta.get("questions", "").split("|") if q.strip()]
    text = text.replace("\r\n", "\n")
    offset = text[: len(text) - len(body)].count("\n") if body and text.endswith(body) else 0
    docs = []
    for passage in split_passages(body.splitlines(), offset):
        shown = f"{title} > {passage.heading}" if passage.heading else title
        passage_text = "\n".join(passage.lines)
        summary = find_first_paragraph(passage_text) if passage.heading else description
        docs.append(
            Doc(
                path=rel,
                doc_type=meta.get("type", default_type),
                title=shown,
                description=summary,
                tags=tags,
                fields={
                    "title": tokenize(title),
                    "aliases": tokenize(" ".join(aliases)),
                    "questions": tokenize(" ".join(questions)),
                    "tags": tokenize(" ".join(tags)),
                    "description": tokenize(summary),
                    "headings": tokenize(passage.heading),
                    "body": tokenize(passage_text),
                },
                lines=passage.lines,
                line_base=passage.start,
            )
        )
    return docs


TYPES_BY_PATH = {
    "docs/CODE-MAP.md": "Code Map",
    "docs/HANDOFF.md": "Handoff",
    "AGENTS.md": "Root Guide",
    "features/README.md": "Feature Maps",
}


def choose_default_type(rel: str) -> str:
    if rel in TYPES_BY_PATH:
        return TYPES_BY_PATH[rel]
    if rel.startswith("specs/"):
        return "Specification"
    if rel.endswith("/AGENTS.md"):
        return "Guide"
    if rel.startswith("docs/research/"):
        return "Research"
    if rel.startswith("docs/agents/"):
        return "Agent Configuration"
    if rel.startswith("features/"):
        return "Feature Map"
    return "Document"


def read_document(file: Path, rel: str) -> list[Doc]:
    text = file.read_text(encoding="utf-8", errors="replace")
    return make_docs(file, rel, text, choose_default_type(rel))


def read_acceptance(source: Source) -> list[Doc]:
    """Index top-level test functions by their runnable pytest node IDs without importing them."""
    tree = ast.parse(source.file.read_text(encoding="utf-8"), filename=source.shown)
    docs = []
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not node.name.startswith("test_"):
            continue
        node_id = f"{source.shown}::{node.name}"
        summary = ast.get_docstring(node) or ""
        docs.append(
            Doc(
                path=node_id,
                doc_type="Acceptance test",
                title=node.name,
                description=summary,
                tags=["acceptance", "test"],
                fields={
                    "title": tokenize(node.name.replace("_", " ")),
                    "description": tokenize(summary),
                    "tags": ["acceptance", "test"],
                },
                lines=[f"def {node.name}"],
                line_base=node.lineno - 1,
            )
        )
    return docs


def load_corpus(root: Path, sources: list[Source] | None = None) -> list[Doc]:
    """Every document of 7.4's list but the canon's rows: `docs/`, the guides, the specifications;
    each as its passages."""
    if sources is None:
        sources = find_sources(root)
    return [
        doc
        for source in sources
        if source.kind != "canon"
        for doc in (
            read_acceptance(source)
            if source.kind == "acceptance"
            else read_document(source.file, source.shown)
        )
    ]


# --- the canon's rows (00, section 7.3) ---------------------------------------------------------


def _format_text(value: Any) -> str:
    """A cell as text; a missing cell is the empty text."""
    return "" if value is None else str(value)


def _list_texts(value: Any) -> list[str]:
    """A cell that holds a list, or one value, as a list of texts; a missing value is left out."""
    if not isinstance(value, list):
        return [] if value is None else [str(value)]
    return [str(v) for v in value if v is not None]


def describe_row(row: dict[str, Any]) -> str:
    """A row's description: the first of DESCRIPTION_KEYS it has; members and states joined."""
    for key in DESCRIPTION_KEYS:
        value = row.get(key)
        if value in (None, "", []):
            continue
        if key in ("members", "states") and isinstance(value, list):
            return ", ".join(read_member_names(value))
        return _format_text(value)
    return ""


def find_words_lines(text: str, count: int) -> list[int] | None:
    """For each entry, in order, the file line of its `words:` key, less one; None when unsure.

    Entries are the items of the top-level `entries:` list, each beginning at column 0 with `- `.
    """
    lines = text.splitlines()
    starts = [i for i, line in enumerate(lines) if line.startswith("- ")]
    if len(starts) != count:
        return None
    bases: list[int] = []
    for n, start in enumerate(starts):
        end = starts[n + 1] if n + 1 < len(starts) else len(lines)
        base = start
        for i in range(start, end):
            line = lines[i]
            if line.startswith(("  words:", "- words:")):
                value = line.split(":", 1)[1].strip()
                # A block scalar (`|`, `>-`, ...) begins on the next line.
                base = i + 1 if value[:1] in ("|", ">") else i
                break
        bases.append(base)
    return bases


def make_canon_row(file: str, doc_type: str, row: dict[str, Any], line_base: int | None) -> Doc:
    name = _format_text(row.get("name"))
    if file == "fields.yaml":
        name = f"{_format_text(row.get('object'))} . {name}"
    aliases = _list_texts(row.get("also_written"))
    description = describe_row(row)
    words = _format_text(row.get("words"))
    return Doc(
        path=f"canon/{file}#{name}",
        doc_type=doc_type,
        title=name,
        description=description,
        tags=[],
        fields={
            "title": tokenize(name),
            "aliases": tokenize(" ".join(aliases)),
            "description": tokenize(description),
            "body": tokenize(" ".join([words, *_list_texts(row.get("fields"))])),
            "tags": tokenize(doc_type),
        },
        lines=[line.rstrip() for line in words.splitlines()],
        line_base=line_base,
        ids=_list_texts(row.get("decided_by")),
    )


def read_canon_rows(root: Path) -> list[Doc]:
    """One entry for each row of each of the nine family files of canon/; none without canon/.
    Raises CanonUnreadable, whose message is the line printed, for a file that does not parse or
    has no list `entries` (00, 7.3), and where PyYAML is missing."""
    canon = root / "canon"
    present = [f for f in CANON_FAMILIES if (canon / f).is_file()]
    if not present:
        return []
    try:
        import yaml  # noqa: F401 (read_yaml imports it; here only its absence is named)
    except ImportError as exc:
        raise CanonUnreadable(
            "search: canon/ needs PyYAML: run"
            " `uv run --no-sync python -X utf8 tools/search/search.py`"
        ) from exc
    docs: list[Doc] = []
    for file in present:
        shown = f"canon/{file}"
        entries = take_list(read_yaml(canon / file, shown, "search"), "entries", shown, "search")
        bases = find_words_lines((canon / file).read_text(encoding="utf-8"), len(entries))
        doc_type = CANON_FAMILIES[file]
        for n, row in enumerate(entries):
            if isinstance(row, dict):
                docs.append(make_canon_row(file, doc_type, row, bases[n] if bases else None))
    return docs


# --- ranking and output ---------------------------------------------------------------------------


@dataclass
class Stats:
    """The BM25 statistics of a corpus: its count of entries, their average weighted length, and
    for each term the count of entries that hold it."""

    count: int
    average_length: float
    frequencies: dict[str, int]


def weigh(doc: Doc) -> Counter[str]:
    """An entry's terms, each counted once for each field it is in, times the field's weight."""
    bag: list[str] = []
    for name, weight in FIELD_WEIGHTS.items():
        bag.extend(doc.fields.get(name, []) * weight)
    return Counter(bag)


def measure(weighted: list[Counter[str]]) -> Stats:
    n = len(weighted)
    frequencies: Counter[str] = Counter()
    for c in weighted:
        frequencies.update(c.keys())
    return Stats(n, sum(sum(c.values()) for c in weighted) / max(n, 1), dict(frequencies))


def rank_bm25(
    docs: list[Doc],
    query: list[str],
    k1: float = 1.4,
    b: float = 0.75,
    stats: Stats | None = None,
) -> list[tuple[float, Doc]]:
    """The entries that hold a word of the query, best first. `stats` are those of `docs`, as the
    index holds them; measured here when not given."""
    weighted = [weigh(d) for d in docs]
    if stats is None:
        stats = measure(weighted)
    n, avgdl, df = stats.count, stats.average_length, stats.frequencies
    results = []
    for d, c in zip(docs, weighted, strict=True):
        dl = sum(c.values())
        score = 0.0
        for term in query:
            tf = c.get(term, 0)
            if not tf:
                continue
            idf = math.log(1 + (n - df[term] + 0.5) / (df[term] + 0.5))
            score += idf * (tf * (k1 + 1)) / (tf + k1 * (1 - b + b * dl / max(avgdl, 1)))
        if score > 0:
            results.append((score, d))
    results.sort(key=lambda r: (-r[0], r[1].path))
    return keep_best_passage(results)


# --- the index (7.4: `./dev docs` "rebuilds its index") -------------------------------------------


def digest(file: Path) -> str:
    return hashlib.sha256(file.read_bytes()).hexdigest()


def describe_sources(sources: list[Source]) -> list[list[str]]:
    """What an index is fresh against: each source's kind, shown path and SHA-256, in order."""
    return [[s.kind, s.shown, digest(s.file)] for s in sources]


def describe_build() -> dict[str, Any]:
    """The index's format, the code that writes it and the specifications' folder it read."""
    return {
        "format": INDEX_FORMAT,
        "builders": [digest(file) for file in BUILDERS],
        "specifications": find_specifications_folder(),
    }


def write_index(root: Path) -> Path:
    """Write the root's index of the search, `.generated/search-index.json`, and return its path.
    Raises CanonUnreadable, as the search does, where a family file of canon/ does not parse."""
    root = root.resolve()
    sources = find_sources(root)
    # The sources' hashes are taken before they are read: a file changed in between leaves an
    # index that is not fresh, never one that is stale.
    described = describe_sources(sources)
    docs = load_corpus(root, sources) + read_canon_rows(root)
    index = {
        **describe_build(),
        "sources": described,
        "stats": asdict(measure([weigh(d) for d in docs])),
        "entries": [asdict(d) for d in docs],
    }
    target = root / INDEX
    target.parent.mkdir(parents=True, exist_ok=True)
    written = target.with_name(target.name + ".tmp")
    text = json.dumps(index, ensure_ascii=False, separators=(",", ":"))
    written.write_text(text, encoding="utf-8", newline="\n")
    written.replace(target)
    return target


def read_index(root: Path) -> tuple[list[Doc], Stats] | None:
    """The entries and statistics of the root's index while it is fresh: the same build (format,
    code, specifications' folder) and the same sources, each with the same bytes. None where it
    is missing, does not parse, or is not fresh."""
    try:
        index = json.loads((root / INDEX).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(index, dict):
        return None
    if {key: index.get(key) for key in ("format", "builders", "specifications")} != (
        describe_build()
    ):
        return None
    try:
        if index.get("sources") != describe_sources(find_sources(root)):
            return None
    except OSError:
        return None
    try:
        return [Doc(**entry) for entry in index["entries"]], Stats(**index["stats"])
    except (KeyError, TypeError):
        return None


def load_entries(root: Path, use_index: bool = True) -> tuple[list[Doc], Stats | None]:
    """Every entry of the search: from the index while it is fresh, with its statistics; else
    read in memory, with none. Raises CanonUnreadable as read_canon_rows does."""
    indexed = read_index(root) if use_index else None
    if indexed is not None:
        return indexed
    return load_corpus(root) + read_canon_rows(root), None


def keep_best_passage(results: list[tuple[float, Doc]]) -> list[tuple[float, Doc]]:
    """One result for each path: a document's best passage, so one long page fills no list."""
    seen: set[str] = set()
    kept = []
    for score, doc in results:
        if doc.path not in seen:
            seen.add(doc.path)
            kept.append((score, doc))
    return kept


def find_best_lines(doc: Doc, query: list[str], limit: int = 3) -> list[str]:
    scored = []
    for idx, line in enumerate(doc.lines):
        toks = set(tokenize(line))
        hits = sum(1 for q in query if q in toks)
        if hits:
            scored.append((-hits, idx, line.strip()))
    scored.sort()
    if doc.line_base is None:
        return [line[:160] for _, _, line in scored[:limit]]
    return [f"L{doc.line_base + idx + 1}: {line[:160]}" for _, idx, line in scored[:limit]]


def rank(root: Path, words: str, use_index: bool = True) -> list[tuple[float, Doc]]:
    """Every entry for `words` with its score, best first, as `./dev search` ranks them."""
    docs, stats = load_entries(root.resolve(), use_index)
    return rank_bm25(docs, tokenize(words), stats=stats)


def find(root: Path, words: str, limit: int, use_index: bool = True) -> list[Doc]:
    """The best `limit` entries for `words`, as `./dev search` ranks them (the cases' check)."""
    return [doc for _score, doc in rank(root, words, use_index)[:limit]]


def format_decided_by(doc: Doc) -> str:
    return "Decided by: " + (", ".join(doc.ids) if doc.ids else "none")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("query", nargs="*", help="search terms")
    parser.add_argument("--limit", type=int, default=8)
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--type", dest="doc_type", help="restrict to one document type")
    parser.add_argument("--tag", help="restrict to documents carrying this tag")
    parser.add_argument(
        "--root", type=Path, default=REPO_ROOT, help="the repository root (default: this one)"
    )
    parser.add_argument("--list-types", action="store_true", help="list document types and counts")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]

    root: Path = args.root.resolve()
    try:
        docs, stats = load_entries(root)
    except CanonUnreadable as exc:
        print(exc, file=sys.stderr)
        return 2
    if args.list_types:
        for doc_type, count in sorted(Counter(d.doc_type for d in docs).items()):
            print(f"{count:4d}  {doc_type}")
        return 0
    if not args.query:
        parser.error("a query is required (or --list-types)")

    # A filter ranks within the entries it keeps: their statistics are measured again.
    if args.doc_type:
        docs, stats = [d for d in docs if d.doc_type.lower() == args.doc_type.lower()], None
    if args.tag:
        docs, stats = [d for d in docs if args.tag.lower() in {t.lower() for t in d.tags}], None

    query = tokenize(" ".join(args.query))
    results = rank_bm25(docs, query, stats=stats)[: args.limit]

    if args.json:
        print(
            json.dumps(
                [
                    {
                        "path": d.path,
                        "type": d.doc_type,
                        "title": d.title,
                        "description": d.description,
                        "tags": d.tags,
                        "score": round(score, 3),
                        "lines": find_best_lines(d, query),
                        **({"ids": d.ids} if d.ids is not None else {}),
                    }
                    for score, d in results
                ],
                indent=2,
            )
        )
        return 0

    if not results:
        print("no matches")
        return 1
    for rank, (score, d) in enumerate(results, 1):
        print(f"{rank}. [{d.doc_type}] {d.title}  ({d.path})  score={score:.2f}")
        if d.description:
            print(f"   {d.description[:200]}")
        for line in find_best_lines(d, query):
            print(f"   {line}")
        if d.ids is not None:
            print(f"   {format_decided_by(d)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
