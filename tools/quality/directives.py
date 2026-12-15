"""The Directives enforcer: `directives.toml` and its check (02, A7, 5.1, 5.7, section 6; R-02-35,
R-02-36; SD-158).

    ./dev check directives [--root <path>] [--base <commit>] [--step <n>]

Six rules, A7's:

- `keys`: every row has the eight keys; `enforcer_kind` is one of five and `state` one of three;
  the pair (`id`, `enforcer`) is unique.
- `enforced`: a row `enforced` has `enforcer` and `test`, and the test's path exists.
- `waived`: a row `waived` has a decision id, `FV-D<n>` or `SD-<n>`, in `waiver`; `paths` is never
  empty; no directive of the table at the base is missing from it.
- `guide`: the lines between `<!-- directives:begin -->` and `<!-- directives:end -->` of
  `docs/OPERATING.md` are the table `render_guide` makes from the rows, in their order.
- `count`: the unenforced rows are as many as `tools/quality/directives-baseline.json` says; the
  baseline is not above the base's but by the unenforced rows of ids the base lacks.
- `touched`: an added or edited path (a deletion is not a touch) that an unenforced row's `paths`
  match, while the row stays unenforced.

The base (7.3): `--base`; at a gate, the tag of the step before; else HEAD. The three tests that
read the base run where the root is the top of a Git working tree; the changed paths are those
that differ from the base, but the waiting list's and the planted violations'. A row is read
whole only when `keys` passes for it; the other rules skip a row it refused.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import tomllib
from collections.abc import Iterator
from dataclasses import dataclass

from _enforcer import Context, EnforcerError, Violation, run_enforcer
from _tree import Tree

ENFORCER = "directives"
RULES = ("keys", "enforced", "waived", "guide", "count", "touched")
TABLE = "directives.toml"
GUIDE = "docs/OPERATING.md"
BASELINE = "tools/quality/directives-baseline.json"
BEGIN = "<!-- directives:begin -->"
END = "<!-- directives:end -->"
KEYS = ("id", "rule", "paths", "enforcer_kind", "enforcer", "test", "state", "waiver")
KINDS = ("architecture", "types", "lint", "runtime", "test")
STATES = ("enforced", "unenforced", "waived")
DECISION = re.compile(r"^(FV-D|SD-)[0-9]+$")


@dataclass(frozen=True)
class Row:
    id: str
    rule: str
    paths: tuple[str, ...]
    enforcer_kind: str
    enforcer: str
    test: str
    state: str
    waiver: str


def parse_rows(text: str, where: str) -> list[dict[str, object]]:
    try:
        rows = tomllib.loads(text).get("directive", [])
    except tomllib.TOMLDecodeError as error:
        raise EnforcerError(f"{where} does not parse: {error}") from error
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise EnforcerError(f"{where}: [[directive]] is not an array of tables")
    return rows


def check_keys(raw: list[dict[str, object]]) -> tuple[list[Row], list[Violation]]:
    """Rule 1: the rows `keys` passes, read whole, and a line for each it refuses."""
    rows: list[Row] = []
    lines: list[Violation] = []
    pairs: set[tuple[str, str]] = set()
    for number, item in enumerate(raw, start=1):
        name = str(item.get("id", f"row {number}"))
        missing = [key for key in KEYS if key not in item]
        if missing:
            lines.append(Violation("keys", TABLE, f'{name}: no key "{missing[0]}"'))
            continue
        if item["enforcer_kind"] not in KINDS:
            lines.append(Violation(
                "keys", TABLE, f'{name}: enforcer_kind "{item["enforcer_kind"]}" is not '
                "architecture, types, lint, runtime or test",
            ))  # fmt: skip
            continue
        if item["state"] not in STATES:
            what = f'state "{item["state"]}" is not enforced, unenforced or waived'
            lines.append(Violation("keys", TABLE, f"{name}: {what}"))
            continue
        if item["state"] == "unenforced" and item["enforcer"]:
            what = f"unenforced with the enforcer {item['enforcer']}: an unenforced row names none"
            lines.append(Violation("keys", TABLE, f"{name}: {what}"))
            continue
        pair = (name, str(item["enforcer"]))
        if pair in pairs:
            what = "a second unenforced row"
            if pair[1]:
                what = f"a second row with the enforcer {pair[1]}"
            lines.append(Violation("keys", TABLE, f"{name}: {what}"))
            continue
        pairs.add(pair)
        paths = item["paths"]
        rows.append(Row(
            id=name, rule=str(item["rule"]),
            paths=tuple(str(p) for p in paths) if isinstance(paths, list) else (str(paths),),
            enforcer_kind=str(item["enforcer_kind"]), enforcer=str(item["enforcer"]),
            test=str(item["test"]), state=str(item["state"]), waiver=str(item["waiver"]),
        ))  # fmt: skip
    return rows, lines


def check_enforced(tree: Tree, rows: list[Row]) -> Iterator[Violation]:
    for row in rows:
        if row.state != "enforced":
            continue
        if not row.enforcer:
            yield Violation("enforced", TABLE, f"{row.id}: enforced with no enforcer")
        elif not row.test:
            yield Violation("enforced", TABLE, f"{row.id}: enforced with no test")
        elif not tree.exists(row.test):
            yield Violation("enforced", TABLE, f"{row.id}: test {row.test} does not exist")


def find_missing(rows: list[Row], base_rows: list[Row]) -> list[str]:
    """The rows of the base the table lacks, each `<id>` or `<id> (<enforcer>)`: a row is missing
    when no row has its (`id`, `enforcer`), but for two moves of one row whose id the table still
    holds: an unenforced row of the base moved to `enforced` or `waived` (6.1), and a row the table
    now holds `unenforced`, which `count` refuses (6.2)."""
    pairs = {(row.id, row.enforcer) for row in rows}
    ids = {row.id for row in rows}
    unenforced = {row.id for row in rows if row.state == "unenforced"}
    missing = []
    for row in base_rows:
        if (row.id, row.enforcer) in pairs or (not row.enforcer and row.id in ids):
            continue
        if row.id in unenforced:
            continue
        missing.append(f"{row.id} ({row.enforcer})" if row.enforcer else row.id)
    return sorted(set(missing))


def check_waived(rows: list[Row], base_rows: list[Row]) -> Iterator[Violation]:
    for row in rows:
        if row.state == "waived" and not row.waiver:
            yield Violation("waived", TABLE, f"{row.id}: waived with no decision id")
        elif row.state == "waived" and not DECISION.match(row.waiver):
            what = f'waiver "{row.waiver}" is not FV-D<n> or SD-<n>'
            yield Violation("waived", TABLE, f"{row.id}: {what}")
        if not row.paths:
            yield Violation("waived", TABLE, f"{row.id}: paths is empty")
    for missing in find_missing(rows, base_rows):
        yield Violation("waived", TABLE, f"{missing}: a row of the base is missing")


def render_guide(rows: list[Row]) -> list[str]:
    """The table of the guide block (A7, rule 4), one line each: what `./dev docs` writes between
    the two markers of docs/OPERATING.md."""

    def cell(text: str) -> str:
        return text.replace("|", "\\|").replace("\n", " ")

    lines = ["| Id | Rule | Paths | Enforcer | State |", "| --- | --- | --- | --- | --- |"]
    for row in rows:
        paths = ", ".join(f"`{path}`" for path in row.paths)
        enforcer = f"`{row.enforcer}`" if row.enforcer else ""
        cells = [row.id, cell(row.rule), cell(paths), cell(enforcer), row.state]
        lines.append("| " + " | ".join(cells) + " |")
    return lines


def read_block(text: str) -> list[str] | None:
    """The lines strictly between the two markers, or None when either is missing."""
    lines = text.splitlines()
    if BEGIN not in lines or END not in lines:
        return None
    start, end = lines.index(BEGIN), lines.index(END)
    return lines[start + 1 : end] if start < end else None


def check_guide(tree: Tree, rows: list[Row]) -> Iterator[Violation]:
    if not tree.exists(GUIDE):
        yield Violation("guide", GUIDE, "the guide is missing")
        return
    block = read_block(tree.read_text(GUIDE))
    if block is None:
        yield Violation("guide", GUIDE, f"no directives block between {BEGIN} and {END}")
    elif block != render_guide(rows):
        what = f"the directives block is not the table of {TABLE}; ./dev docs"
        yield Violation("guide", GUIDE, what)


def read_baseline(text: str, where: str) -> int:
    try:
        value = json.loads(text)["unenforced"]
    except (json.JSONDecodeError, KeyError, TypeError) as error:
        raise EnforcerError(f'{where}: not {{"unenforced": <n>}}: {error}') from error
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise EnforcerError(f"{where}: unenforced {value!r} is not a count")
    return value


def check_count(
    tree: Tree, rows: list[Row], base_rows: list[Row] | None, base_baseline: int | None
) -> Iterator[Violation]:
    if not tree.exists(BASELINE):
        raise EnforcerError(f"{BASELINE}: the data file is missing")
    baseline = read_baseline(tree.read_text(BASELINE), BASELINE)
    count = sum(row.state == "unenforced" for row in rows)
    if count != baseline:
        yield Violation(
            "count", BASELINE, f"{count} unenforced row in {TABLE}, the baseline says {baseline}"
        )
    if base_rows is None or base_baseline is None:
        return
    known = {row.id for row in base_rows}
    new = sum(row.state == "unenforced" and row.id not in known for row in rows)
    if baseline > base_baseline + new:
        yield Violation(
            "count", BASELINE, f"{baseline} is higher than {base_baseline} at the base, and the "
            "change adds no unenforced row of a new id"
            if new == 0 else f"{baseline} is higher than {base_baseline} at the base by more "
            f"than the {new} unenforced row(s) of new ids",
        )  # fmt: skip


def glob_to_regex(pattern: str) -> re.Pattern[str]:
    """A path glob of 5.1: `**` any depth, `*` and `?` within one folder."""
    parts = re.split(r"(\*\*/?|\*|\?)", pattern)
    out = []
    for part in parts:
        if part in ("**", "**/"):
            out.append(".*")
        elif part == "*":
            out.append("[^/]*")
        elif part == "?":
            out.append("[^/]")
        else:
            out.append(re.escape(part))
    return re.compile("^" + "".join(out) + "$")


HISTORICAL_BASE = "ca804aaaea64eff1c132b61b862c57a851046e16"
HISTORICAL_HEAD = "abd48061b97913b59b22261ab30def313c4d694d"
HISTORICAL_TABLE = "tools/quality/step-1-historical-directives.tsv"
HISTORICAL_DIGEST = "eeb54b3f5410c4fb8e574f9018118e37e1f70ebdeb5bd2c5d8c8b8d614ab8d2b"


def historical_step_one_matches(tree: Tree) -> set[tuple[str, str, str]]:
    """OVE-264: the owner's Step 1 disposition of 154 pre-enforcer matches.

    The ordinary hook, CI, and every later gate still enforce the original rule.
    A subsequent edit, including a committed edit later reverted, ends the
    historical disposition for that file.
    """
    ctx = tree.context
    if ctx.step != 1 or ctx.base is not None or not tree.exists(HISTORICAL_TABLE):
        return set()
    text = tree.read_text(HISTORICAL_TABLE)
    if hashlib.sha256(text.encode()).hexdigest() != HISTORICAL_DIGEST:
        raise EnforcerError(f"{HISTORICAL_TABLE}: differs from the owner's 154 approved matches")
    if ctx.run_git("rev-parse", "step-0^{commit}").strip() != HISTORICAL_BASE:
        return set()
    if ctx.run_git("merge-base", HISTORICAL_HEAD, "HEAD").strip() != HISTORICAL_HEAD:
        return set()
    changed = set(
        ctx.run_git(
            "log",
            "--format=",
            "--name-only",
            "-z",
            "--no-renames",
            "--diff-merges=first-parent",
            f"{HISTORICAL_HEAD}..HEAD",
        ).split("\0")
    )
    changed.update(
        ctx.run_git("diff", "--cached", "--no-renames", "--name-only", HISTORICAL_HEAD).splitlines()
    )
    changed.update(ctx.run_git("diff", "--no-renames", "--name-only", HISTORICAL_HEAD).splitlines())
    original = ctx.read_at(HISTORICAL_HEAD, TABLE)
    if not original:
        return set()
    rules = {
        row["id"]: row["rule"]
        for row in parse_rows(original, TABLE)
        if row["state"] == "unenforced"
    }
    entries = [line.split("\t") for line in text.splitlines()[1:]]
    paths = sorted({p for _, p, _ in entries if p not in changed and (ctx.root / p).is_file()})
    if not paths:
        return set()
    # Read the actual worktree, including a path with an assume-unchanged index flag.
    # Git applies the same path-specific clean filters it used for the recorded blobs.
    blobs = dict(zip(paths, ctx.run_git("hash-object", "--", *paths).splitlines(), strict=True))
    qualified = set()
    for directive, path, blob in entries:
        if blobs.get(path) == blob:
            qualified.add((directive, rules[directive], path))
    return qualified


def check_touched(tree: Tree, rows: list[Row], changed: list[str]) -> Iterator[Violation]:
    qualified = historical_step_one_matches(tree)
    for row in rows:
        if row.state != "unenforced":
            continue
        patterns = [glob_to_regex(p) for p in row.paths]
        for path in changed:
            if any(p.match(path) for p in patterns) and (row.id, row.rule, path) not in qualified:
                yield Violation(
                    "touched", path, f"{row.id} is unenforced and governs this path; enforce or "
                    "waive it in this change",
                )  # fmt: skip


def find_violations(context: Context) -> Iterator[Violation]:
    tree = Tree(context)
    if not tree.exists(TABLE):
        raise EnforcerError(f"{TABLE}: the data file is missing")
    rows, refused = check_keys(parse_rows(tree.read_text(TABLE), TABLE))
    base_rows = base_baseline = None
    changed: list[str] = []
    if context.is_repository():
        base = context.choose_base()
        table = context.read_at(base, TABLE)
        base_rows = check_keys(parse_rows(table, f"{TABLE} at {base}"))[0] if table else []
        baseline = context.read_at(base, BASELINE)
        base_baseline = read_baseline(baseline, f"{BASELINE} at {base}") if baseline else None
        # John, 2026-12-02 (02's build questions, entry 57, ruling a): a deleted path is governed no
        # longer, so a deletion is not a touch; only what the change adds or edits is `touched`.
        diff = context.run_git("diff", "--name-only", "--diff-filter=d", "-z", base)
        listed = diff.split("\0")
        changed = [path for path in listed if path and tree.is_read(path)]
    elif context.base is not None:
        where = context.root
        raise EnforcerError(f"--base needs a Git working tree, and {where} is not the top of one")
    yield from refused
    yield from check_enforced(tree, rows)
    yield from check_waived(rows, base_rows or [])
    yield from check_guide(tree, rows)
    yield from check_count(tree, rows, base_rows, base_baseline)
    yield from check_touched(tree, rows, changed)


if __name__ == "__main__":
    sys.exit(run_enforcer(ENFORCER, RULES, find_violations))
