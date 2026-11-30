#!/usr/bin/env python3
"""Search the Mission Control documents and the rows of the canon (`./dev search`).

Corpus (relative to the repository root, or to --root):
  GLOSSARY.md (one document), docs/adr, docs/knowledge, docs/agents, docs/research, the module
  AGENTS.md guides (src, packages, integrations, tests, skills, deployments, agent_server), the
  operator guides docs/DEVELOPMENT.md, MISSION_CONTROL_LOCAL_API.md and WSL2_WORKER_RUNBOOK.md,
  two Sprint OC entrypoints (NEXT-SESSION, APPLICATION-PORTS), and one entry for each row of each
  of the nine family files of canon/ (00, section 7.3). --programs adds every non-archive
  docs/specs program.

Every entry is ranked with BM25 over weighted fields: title, aliases, questions, tags,
description, headings and body. camelCase identifiers are also split into words. A canon row's
path is `canon/<file>#<name>` (`canon/fields.yaml#<object> . <name>` for a field); its result
ends with the line `Decided by: <ids>`, each of which `./dev why` opens. A line of a canon row is
shown as `L<n>:`, its line in the file, only where that line is known.

The documents need only the standard library; the canon's rows need PyYAML, so run it in the
repository environment: `uv run --no-sync python -X utf8 tools/search/search.py <words>`.

Usage:
  python tools/search/search.py "urgent stop fence"
  python tools/search/search.py "blob states" --limit 5 --json
  python tools/search/search.py "mission-db" --type "Decision Record"
  python tools/search/search.py --list-types
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools" / "canon"))

from names import (  # noqa: E402 (tools/canon is a folder of modules, not a package)
    FILES,
    CanonUnreadable,
    read_member_names,
    read_yaml,
    take_list,
)

DEFAULT_PATHS = (
    "GLOSSARY.md",
    "docs/adr",
    "docs/knowledge",
    "docs/agents",
    "docs/research",
    "docs/DEVELOPMENT.md",
    "docs/MISSION_CONTROL_LOCAL_API.md",
    "docs/WSL2_WORKER_RUNBOOK.md",
    # Keep current working-state discovery bounded; --programs opts in to the rest.
    "docs/specs/provider-consolidation-2026-10/sprint-oc/NEXT-SESSION.md",
    "docs/specs/provider-consolidation-2026-10/sprint-oc/APPLICATION-PORTS.md",
)
MODULE_GUIDE_DIRS = (
    "src",
    "packages",
    "integrations",
    "tests",
    "skills",
    "deployments",
    "agent_server",
)
GUIDE_SKIP_PARTS = {"fixtures", "node_modules", ".venv", "__pycache__", ".claude"}

# The type each row of the nine family files of canon/ is given (00, section 7.3), by the file's
# stem; the files are names.FILES, and only these nine of the twelve give rows.
ROW_TYPES = {
    "glossary": "term",
    "fields": "contract field",
    "state-machines": "state machine",
    "procedures": "procedure",
    "modules": "module",
    "closed-sets": "closed set",
    "events": "event",
    "operations": "operation",
    "data": "table or function",
}
CANON_FAMILIES = {
    name: ROW_TYPES[name.removesuffix(".yaml")]
    for name in FILES
    if name.removesuffix(".yaml") in ROW_TYPES
}
# A row's description: the first of these keys the row has (00, section 7.3).
DESCRIPTION_KEYS = ("meaning", "purpose", "members", "states")


def module_guides(root: Path) -> list[Path]:
    """Nested module guides (the closest AGENTS.md to a code path), not the root guide."""
    found: list[Path] = []
    for name in MODULE_GUIDE_DIRS:
        base = root / name
        if base.is_dir():
            found.extend(
                g
                for g in sorted(base.rglob("AGENTS.md"))
                if not GUIDE_SKIP_PARTS.intersection(g.relative_to(root).parts)
            )
    return found


def program_roots(root: Path) -> list[Path]:
    """Every active (non-archive) docs/specs program folder, for --programs."""
    specs = root / "docs" / "specs"
    if not specs.is_dir():
        return []
    return [d for d in sorted(specs.iterdir()) if d.is_dir() and d.name != "archive"]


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
def stem(token: str) -> str:
    for suffix in ("ations", "ation", "ings", "ing", "ies", "ers", "ed", "es", "s"):
        if token.endswith(suffix) and len(token) - len(suffix) >= 3:
            return token[: -len(suffix)]
    return token


def tokenize(text: str) -> list[str]:
    tokens = TOKEN_RE.findall(text.lower())
    for word in WORD_RE.findall(text):
        parts = CAMEL_SPLIT.split(word)
        if len(parts) > 1:
            tokens.extend(p.lower() for p in parts if len(p) > 1)
    return [stem(t) for t in tokens if t not in STOP and len(t) > 1]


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


def first_heading(body: str) -> str:
    for line in body.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return ""


def first_paragraph(body: str) -> str:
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


EXPLAINED_BY = re.compile(r"^Explained by \(docs/knowledge\): (.+)$", re.MULTILINE)


def inherited_signals(root: Path, path: Path, body: str) -> tuple[list[str], list[str]]:
    """A generated module guide inherits the aliases and questions of the concepts explaining it."""
    if path.name != "AGENTS.md":
        return [], []
    match = EXPLAINED_BY.search(body)
    if not match:
        return [], []
    aliases: list[str] = []
    questions: list[str] = []
    for slug in (name.strip() for name in match.group(1).split(",")):
        concept = root / "docs" / "knowledge" / f"{slug}.md"
        if not concept.is_file():
            continue
        meta, _ = split_frontmatter(concept.read_text(encoding="utf-8", errors="replace"))
        aliases += parse_tags(meta.get("aliases", ""))
        questions += [q.strip() for q in meta.get("questions", "").split("|") if q.strip()]
    return aliases, questions


def make_doc(root: Path, path: Path, rel: str, text: str, default_type: str) -> Doc:
    meta, body = split_frontmatter(text)
    title = meta.get("title") or first_heading(body) or path.stem
    description = meta.get("description") or first_paragraph(body)
    tags = parse_tags(meta.get("tags", ""))
    aliases = parse_tags(meta.get("aliases", ""))
    questions = [q.strip() for q in meta.get("questions", "").split("|") if q.strip()]
    inherited_aliases, inherited_questions = inherited_signals(root, path, body)
    aliases += inherited_aliases
    questions += inherited_questions
    headings = [line.lstrip("#").strip() for line in body.splitlines() if line.startswith("#")]
    return Doc(
        path=rel,
        doc_type=meta.get("type", default_type),
        title=title,
        description=description,
        tags=tags,
        fields={
            "title": tokenize(title),
            "aliases": tokenize(" ".join(aliases)),
            "questions": tokenize(" ".join(questions)),
            "tags": tokenize(" ".join(tags)),
            "description": tokenize(description),
            "headings": tokenize(" ".join(headings)),
            "body": tokenize(body),
        },
        lines=[line.rstrip() for line in body.splitlines()],
    )


def default_type_for(path: Path) -> str:
    if path.name == "GLOSSARY.md":
        return "Glossary"
    parts = {p.lower() for p in path.parts}
    if "adr" in parts:
        return "Decision Record"
    if "knowledge" in parts:
        return "Concept"
    if "research" in parts:
        return "Research"
    if path.name == "AGENTS.md":
        return "Module Guide"
    if "agents" in parts:
        return "Agent Configuration"
    return "Document"


def load_corpus(root: Path, paths: list[Path]) -> list[Doc]:
    docs: list[Doc] = []
    resolved_root = root.resolve()
    for base in paths:
        if not base.exists():
            continue
        files = [base] if base.is_file() else sorted(base.rglob("*.md"))
        for file in files:
            try:
                rel = str(file.resolve().relative_to(resolved_root)).replace("\\", "/")
            except ValueError:
                rel = "../" + str(file.resolve().relative_to(resolved_root.parent)).replace(
                    "\\", "/"
                )
            text = file.read_text(encoding="utf-8", errors="replace")
            docs.append(make_doc(root, file, rel, text, default_type_for(file)))
    return docs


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
            "body": tokenize(words),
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


def bm25(
    docs: list[Doc], query: list[str], k1: float = 1.4, b: float = 0.75
) -> list[tuple[float, Doc]]:
    weighted = []
    for d in docs:
        bag: list[str] = []
        for name, weight in FIELD_WEIGHTS.items():
            bag.extend(d.fields.get(name, []) * weight)
        weighted.append(Counter(bag))
    n = len(docs)
    avgdl = sum(sum(c.values()) for c in weighted) / max(n, 1)
    df: Counter[str] = Counter()
    for c in weighted:
        for term in c:
            df[term] += 1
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
    return results


def best_lines(doc: Doc, query: list[str], limit: int = 3) -> list[str]:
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
    parser.add_argument(
        "--programs",
        action="store_true",
        help="also search every active docs/specs program (archive stays excluded)",
    )
    parser.add_argument("--list-types", action="store_true", help="list document types and counts")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]

    root: Path = args.root
    paths = [
        *(root / p for p in DEFAULT_PATHS),
        *module_guides(root),
        *(program_roots(root) if args.programs else []),
    ]
    try:
        docs = load_corpus(root, paths) + read_canon_rows(root)
    except CanonUnreadable as exc:
        print(exc, file=sys.stderr)
        return 2
    if args.list_types:
        for doc_type, count in sorted(Counter(d.doc_type for d in docs).items()):
            print(f"{count:4d}  {doc_type}")
        return 0
    if not args.query:
        parser.error("a query is required (or --list-types)")

    if args.doc_type:
        docs = [d for d in docs if d.doc_type.lower() == args.doc_type.lower()]
    if args.tag:
        docs = [d for d in docs if args.tag.lower() in {t.lower() for t in d.tags}]

    query = tokenize(" ".join(args.query))
    results = bm25(docs, query)[: args.limit]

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
                        "lines": best_lines(d, query),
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
        for line in best_lines(d, query):
            print(f"   {line}")
        if d.ids is not None:
            print(f"   {format_decided_by(d)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
