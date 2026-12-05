"""`./dev sweep <base>`: the workaround sweep, A8, from `<base>` to the head (02, A8, 5.8, 7.4).

    ./dev sweep step-0

Over every file of the target layout (off the waiting list, outside `tests/enforcers/`) that
differs between `<base>` and HEAD, the committed change (A10: lines 2 to 4 check H), five searches
(FV-D148):

1. `sql`'s two rules, the enforcer's own functions, on those files: a hit.
2. `doubles`' three rules, the enforcer's own functions, on those files: a hit; and, as candidates,
   every class under `src` whose name or docstring holds "stand-in", "placeholder", "temporary",
   "for now" or "until". A hit or a candidate that `stand-ins.toml` lists, with `ends_at_step` not
   reached, is printed, marked so, and does not fail.
3. Under `src`: a function whose whole body is `pass`, `...` or `raise NotImplementedError` (not a
   member of a `Protocol`, an `abstractmethod` or an `overload`, which declare: 02's build question
   52); the text "TODO", "FIXME" or "not implemented". Under `tests`: a skipped or
   expected-to-fail test. A hit.
4. A second path beside the real one, as candidates: a comparison with the text "local", "dev",
   "test", "ci", "staging" or "production"; the environment read outside `bootstrap/`; a setting
   whose name holds ENABLE, DISABLE, USE_, SKIP, FAKE, MOCK or LEGACY.
5. As candidates: a module-level name in upper case under `src` bound to a number that no
   starting-values table of a specification's section 15 names with that file in its column
   "File" (read from `DEV_SPECS_DIR`; without it, every such name is a candidate).

A candidate's ruling is a row of `tools/quality/sweep-rulings.toml`, read from the working tree
(5.8), answering the candidate whose `search`, `path` and `text` are its own. Each line has 7.3's
form with `sweep.<search>` as the rule. It exits 1 on a hit of searches 1 to 3 or a candidate ruled
`defect`, as the gate's line 2 does; a candidate with no ruling is printed and fails only the gate's
review (A10, line 4). Exit 2 when it could not run.
"""

from __future__ import annotations

import ast
import os
import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.append(str(ROOT / "tools" / "quality"))  # after the standard library: see _launch.py
from _enforcer import Context, EnforcerError  # noqa: E402
from _tree import SOURCE, Tree, map_parents, read_strings  # noqa: E402
from doubles import PREFIXES, find_prefixes, find_standins, find_tests, read_rows  # noqa: E402
from sql import find_settings, find_strings, read_allowed  # noqa: E402

RULINGS = "tools/quality/sweep-rulings.toml"
STAND_INS = "tools/quality/stand-ins.toml"
RULING_KEYS = ("search", "path", "text", "ruling", "reason", "step")
STAND_IN_WORDS = ("stand-in", "placeholder", "temporary", "for now", "until")
UNFINISHED = re.compile(r"\b(TODO|FIXME)\b|not implemented", re.IGNORECASE)
PLACE_WORDS = frozenset({"local", "dev", "test", "ci", "staging", "production"})
SWITCH_WORDS = ("ENABLE", "DISABLE", "USE_", "SKIP", "FAKE", "MOCK", "LEGACY")
BOOTSTRAP = f"{SOURCE}/bootstrap/"
CONSTANT = re.compile(r"^[A-Z][A-Z0-9_]*$")


@dataclass(frozen=True)
class Found:
    search: int
    path: str
    line: int
    text: str  # a hit's word, or a candidate's line trimmed
    candidate: bool
    listed: bool = False  # in stand-ins.toml, its step not reached: printed, never failing (A8)


@dataclass(frozen=True)
class Ruling:
    search: int
    path: str
    text: str
    ruling: str


class SweepError(Exception):
    """The sweep could not run: exit 2."""


# ------------------------------------------------------------------------------- the files


def changed_files(tree: Tree, base: str) -> list[str]:
    """The files of the target layout that differ between the base and HEAD, the committed change
    (7.4: "from <base> to the head"); a file new beside it is not among them. They are read as the
    working tree holds them, which at a gate run in a clean clone of H is H itself."""
    context = tree.context
    context.run_git("rev-parse", "--verify", "--quiet", f"{base}^{{commit}}")
    listed = context.run_git("diff", "--name-only", "-z", "--diff-filter=d", base, "HEAD")
    paths = {p for p in listed.split("\0") if p and tree.is_read(p)}
    return sorted(p for p in paths if (tree.root / p).is_file())


def line_text(tree: Tree, path: str, line: int) -> str:
    lines = tree.read_text(path).splitlines()
    return lines[line - 1].strip() if 0 < line <= len(lines) else ""


# ---------------------------------------------------------------------------- the searches


def search_sql(tree: Tree, paths: list[str]) -> Iterator[Found]:
    """Search 1: `./dev check sql`'s two rules, run on the changed files (A8)."""
    for found in [*find_strings(tree, read_allowed(tree), paths), *find_settings(tree, paths)]:
        yield Found(1, found.path, found.line or 0, found.message, False)


def listed_stand_ins(tree: Tree, step: int) -> set[tuple[str, str]]:
    """(name, path) of every stand-in of `stand-ins.toml` whose step is not reached, read by the
    `doubles` enforcer's own reader, which refuses a malformed file (exit 2)."""
    if not tree.exists(STAND_INS):
        return set()
    return {
        (str(r["name"]), str(r["path"]))
        for r in read_rows(tree)
        if int(str(r["ends_at_step"])) > step
    }


def search_doubles(tree: Tree, paths: list[str], step: int) -> Iterator[Found]:
    """Search 2: `./dev check doubles`'s rules on the changed files, then the stand-in words. A hit
    that `stand-ins.toml` lists, its step not reached, is printed and does not fail (A8)."""
    listed = listed_stand_ins(tree, step)
    source = [p for p in paths if p.startswith("src/") and p.endswith(".py")]
    for found in [*find_prefixes(tree, source), *find_tests(tree, source)]:
        name = found.message.split(" ", 1)[0]
        listed_here = found.rule == "prefix" and (name, found.path) in listed
        yield Found(2, found.path, found.line or 0, found.message, False, listed=listed_here)
    for violation in find_standins(tree, step):
        yield Found(2, violation.path, violation.line or 0, violation.message, False)
    for path in source:
        for found in ast.walk(tree.parse(path)):
            if not isinstance(found, ast.ClassDef) or found.name.startswith(PREFIXES):
                continue
            words = f"{found.name} {ast.get_docstring(found) or ''}".lower()
            spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", found.name).lower()
            if any(w in words or w in spaced for w in STAND_IN_WORDS):
                text = line_text(tree, path, found.lineno)
                in_list = (found.name, path) in listed
                yield Found(2, path, found.lineno, text, True, listed=in_list)


def is_constant(statement: ast.stmt, kind: type | None = None, value: object = None) -> bool:
    """A statement that is one constant: of a kind (`str`, for a docstring), or one value."""
    if not isinstance(statement, ast.Expr) or not isinstance(statement.value, ast.Constant):
        return False
    held = statement.value.value
    return isinstance(held, kind) if kind is not None else held is value


def is_empty_body(
    function: ast.FunctionDef | ast.AsyncFunctionDef, path: str, owner: ast.AST | None
) -> bool:
    body = [s for s in function.body if not is_constant(s, kind=str)]  # a docstring is no body
    if len(body) != 1:
        return False
    only = body[0]
    if isinstance(only, ast.Pass) or is_constant(only, value=Ellipsis):
        return True
    if isinstance(only, ast.Raise) and only.exc is not None:
        # 06 §8 requires these two explicit refusals on the async checkpoint saver.
        # A different exception, method or message is outside that contract.
        if (
            path == f"{SOURCE}/adapters/providers/deep_agents/checkpoint_store.py"
            and isinstance(owner, ast.ClassDef)
            and owner.name == "ProviderSaver"
            and isinstance(only.exc, ast.Call)
            and isinstance(only.exc.func, ast.Name)
            and only.exc.func.id == "NotImplementedError"
            and len(only.exc.args) == 1
            and not only.exc.keywords
            and isinstance(only.exc.args[0], ast.Constant)
            and (type(function), function.name, only.exc.args[0].value)
            in (
                (ast.FunctionDef, "get_tuple", "async only"),
                (ast.AsyncFunctionDef, "adelete_thread", "removal is by retention"),
            )
        ):
            return False
        raised = only.exc.func if isinstance(only.exc, ast.Call) else only.exc
        return isinstance(raised, ast.Name) and raised.id == "NotImplementedError"
    return False


def is_protocol_member(function: ast.AST, parents: dict[ast.AST, ast.AST]) -> bool:
    """A method of a `Protocol` or an `abstractmethod` declares; its body is no workaround."""
    owner = parents.get(function)
    if isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
        decorators = {getattr(d, "id", getattr(d, "attr", "")) for d in function.decorator_list}
        if decorators & {"abstractmethod", "overload"}:
            return True
    if isinstance(owner, ast.ClassDef):
        bases = {getattr(b, "id", getattr(b, "attr", "")) for b in owner.bases}
        return "Protocol" in bases
    return False


def search_unfinished(tree: Tree, paths: list[str]) -> Iterator[Found]:
    for path in paths:
        if path.startswith("src/"):
            for number, text in enumerate(tree.read_text(path).splitlines(), start=1):
                match = UNFINISHED.search(text)
                if match:
                    yield Found(3, path, number, match.group(0), False)
            if path.endswith(".py"):
                module = tree.parse(path)
                parents = map_parents(module)
                for node in ast.walk(module):
                    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                        if is_empty_body(node, path, parents.get(node)) and not is_protocol_member(
                            node, parents
                        ):
                            yield Found(3, path, node.lineno, f"{node.name} has no body", False)
        elif path.startswith("tests/") and path.endswith(".py"):
            yield from find_skipped(tree, path)


def find_skipped(tree: Tree, path: str) -> Iterator[Found]:
    for node in ast.walk(tree.parse(path)):
        if isinstance(node, ast.Attribute) and node.attr in ("skip", "skipif", "xfail"):
            if isinstance(node.value, ast.Attribute | ast.Name):
                owner = getattr(node.value, "attr", getattr(node.value, "id", ""))
                if owner in ("mark", "pytest"):
                    yield Found(3, path, node.lineno, f"a test is {node.attr}ped", False)


def search_second_paths(tree: Tree, paths: list[str]) -> Iterator[Found]:
    for path in paths:
        if not path.startswith("src/") or not path.endswith(".py"):
            continue
        module = tree.parse(path)
        lines: set[int] = set()
        for node in ast.walk(module):
            if isinstance(node, ast.Compare):
                texts = [
                    c.value for c in [node.left, *node.comparators] if isinstance(c, ast.Constant)
                ]
                if any(isinstance(t, str) and t.lower() in PLACE_WORDS for t in texts):
                    lines.add(node.lineno)
            elif isinstance(node, ast.Attribute) and node.attr in ("environ", "getenv"):
                if not path.startswith(BOOTSTRAP):
                    lines.add(node.lineno)
        for text, line in read_strings(module):
            if text.startswith("MC_") and any(w in text for w in SWITCH_WORDS):
                lines.add(line)
        for line in sorted(lines):
            yield Found(4, path, line, line_text(tree, path, line), True)


def starting_values(specs: Path | None) -> set[tuple[str, str]] | None:
    """(name, file) named by each starting-values table of the specifications' sections 15; None
    without `DEV_SPECS_DIR`."""
    if specs is None:
        return None
    named: set[tuple[str, str]] = set()
    for spec in sorted((specs / "mc").glob("*.md")) + sorted((specs / "ks").glob("*.md")):
        header: list[str] | None = None
        for line in spec.read_text(encoding="utf-8").splitlines():
            if not line.startswith("|"):
                header = None
                continue
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if cells and cells[0] == "Starting value" and "File" in cells:
                header = cells
            elif header and not set(line) <= set("|- "):
                file_cell = cells[header.index("File")] if len(cells) == len(header) else ""
                files = list(re.findall(r"`([^`]+\.py)`", file_cell))
                files = [f if f.startswith("src/") else f"{SOURCE}/{f}" for f in files]
                for name in re.findall(r"`([A-Z][A-Z0-9_]*)`", line):
                    named.update((name, f) for f in files)
    return named


def bound_number(node: ast.stmt) -> list[ast.expr]:
    """The targets of a module-level assignment of a number, or none."""
    value = getattr(node, "value", None)
    if not isinstance(value, ast.Constant) or isinstance(value.value, bool):
        return []
    if not isinstance(value.value, int | float):
        return []
    if isinstance(node, ast.Assign):
        return list(node.targets)
    return [node.target] if isinstance(node, ast.AnnAssign) else []


def search_constants(
    tree: Tree, paths: list[str], named: set[tuple[str, str]] | None
) -> Iterator[Found]:
    for path in paths:
        if not path.startswith("src/") or not path.endswith(".py"):
            continue
        for node in tree.parse(path).body:
            for target in bound_number(node):
                if isinstance(target, ast.Name) and CONSTANT.match(target.id):
                    if named is None or (target.id, path) not in named:
                        yield Found(5, path, node.lineno, line_text(tree, path, node.lineno), True)


# ----------------------------------------------------------------------------- the rulings


def read_rulings(tree: Tree) -> list[Ruling]:
    if not tree.exists(RULINGS):
        return []
    rows = tree.read_toml(RULINGS).get("ruling", [])
    found = []
    for number, row in enumerate(rows, start=1):
        missing = [k for k in RULING_KEYS if not isinstance(row, dict) or k not in row]
        if missing:
            raise SweepError(f'{RULINGS}: ruling {number} has no key "{missing[0]}"')
        if row["ruling"] not in ("allowed", "defect") or row["search"] not in (2, 4, 5):
            raise SweepError(
                f"{RULINGS}: ruling {number}: search 2, 4 or 5, ruling allowed or defect"
            )
        found.append(
            Ruling(
                int(row["search"]), str(row["path"]), str(row["text"]).strip(), str(row["ruling"])
            )
        )
    return found


def judge(found: list[Found], rulings: list[Ruling]) -> tuple[list[str], int]:
    """The lines to print, and the exit: 1 on a hit or a candidate ruled `defect`."""
    by_key = {(r.search, r.path, r.text): r.ruling for r in rulings}
    lines, failed = [], False
    for item in found:
        where = f"{item.path}:{item.line}"
        if item.listed:  # A8: listed in stand-ins.toml, its step not reached: printed, no fail
            lines.append(f"sweep.{item.search}: {where}: {item.text} (listed in {STAND_INS})")
            continue
        if not item.candidate:
            lines.append(f"sweep.{item.search}: {where}: {item.text}")
            failed = True
            continue
        ruling = by_key.get((item.search, item.path, item.text))
        if ruling == "defect":
            lines.append(f'sweep.{item.search}: {where}: candidate "{item.text}" is ruled a defect')
            failed = True
        elif ruling is None:
            lines.append(f'sweep.{item.search}: {where}: candidate "{item.text}" has no ruling')
    return lines, 1 if failed else 0


def sweep(base: str, step: int = 1) -> int:
    tree = Tree(Context(root=ROOT, base=base, step=None))
    specs_dir = os.environ.get("DEV_SPECS_DIR")
    specs = Path(specs_dir) if specs_dir and Path(specs_dir).is_dir() else None
    try:
        paths = changed_files(tree, base)
        found = [
            *search_sql(tree, paths),
            *search_doubles(tree, paths, step),
            *search_unfinished(tree, paths),
            *search_second_paths(tree, paths),
            *search_constants(tree, paths, starting_values(specs)),
        ]
        lines, code = judge(found, read_rulings(tree))
    except (EnforcerError, SweepError) as error:
        print(f"dev: sweep {base}: could not run: {error}", file=sys.stderr)
        return 2
    if specs is None:
        print(
            "dev: sweep: DEV_SPECS_DIR is not set; every constant is a candidate", file=sys.stderr
        )
    for line in lines:
        print(line)
    return code


def step_of(base: str) -> int:
    """The step a sweep from `step-<n-1>` serves: n; 1 for any other base."""
    match = re.fullmatch(r"step-([0-9]+)", base)
    return int(match.group(1)) + 1 if match else 1


def main(argv: list[str]) -> int:
    if argv in (["-h"], ["--help"]):
        print((__doc__ or "").strip())
        print("\nExample: ./dev sweep step-0")
        return 0
    if len(argv) != 1:
        print("usage: ./dev sweep <base>, such as ./dev sweep step-0", file=sys.stderr)
        return 2
    return sweep(argv[0], step_of(argv[0]))
