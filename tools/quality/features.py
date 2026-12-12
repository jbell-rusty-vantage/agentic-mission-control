"""The Features enforcer: a feature map names only what exists (MCB-16; AS-D64).

    ./dev check features [--root <path>]

It reads every Markdown file of `features/`: each inline code span, each line of a fenced block
and each relative link.

- `operation`: `missionctl <operation>` names an operation the registry does not put on the CLI,
  or a flag that is neither one of that operation's fields nor a flag of every command (`--json`,
  `--profile`, `--server`, `--request-id`); or `POST /v1/acts/<operation>` or
  `/v1/reads/<operation>` names one the registry does not hold.
- `command`: `./dev <command>` names a command `./dev` does not have.
- `path`: a path the map names, in code or as a relative link, is not in the tree. A path with a
  placeholder (`RUN_ID`: a segment in capitals with no file suffix; `<id>`, `*`, `{`), an absolute
  or home path, an address, and any path through a `.generated/` folder (untracked files a clean
  clone has not written) are not read.

The registry is the tree's `.generated/registry.json` (`./dev docs --snapshot` writes it), else the
newest `releases/<release>/registry.json`; `./dev`'s commands are read from the tree's
`tools/dev/dev_cli.py` (every `add_parser` name, and the keys of its `*_COMMANDS` tables). A tree
that has neither, such as a planted violation, is judged against this repository's. Standard
library only, like every enforcer.
"""

from __future__ import annotations

import ast
import json
import re
import shlex
import sys
from collections.abc import Iterator
from pathlib import Path

from _enforcer import Context, EnforcerError, Violation, run_enforcer
from _tree import REPOSITORY, Tree

ENFORCER = "features"
RULES = ("operation", "command", "path")
FEATURES = "features/"
CLI = "tools/dev/dev_cli.py"
SNAPSHOT = ".generated/registry.json"
GLOBAL_FLAGS = frozenset({"--json", "--profile", "--server", "--request-id"})
SPAN = re.compile(r"(?<!`)`([^`\n]+)`(?!`)")
LINK = re.compile(r"\]\(([^)\s]+)\)")
ROUTE = re.compile(r"/v1/(?:acts|reads)/([a-z_]+)")
# A placeholder is a segment in capitals with no file suffix (`RUN_ID`, not `BUILD.md`), or a
# word with `<`, `*`, `{` or `...`.
PLACEHOLDER = re.compile(r"(^|/)[A-Z][A-Z0-9_]*(/|$)|[<>*{}]|\.\.\.")
# `.generated/`, anywhere in a path: untracked files a clean clone has not written yet.
GENERATED = re.compile(r"(^|/)\.generated/")
FILE_LIKE = re.compile(r"^[\w.-]+(/[\w.@-]*)+$")


def release_order(path: Path) -> list[object]:
    """A release folder's name as numbers, so that 0.2.10 follows 0.2.9."""
    return [int(x) if x.isdigit() else x for x in re.split(r"[.-]", path.parent.name)]


def read_registry(tree: Tree) -> dict[str, dict[str, object]]:
    return read_registry_at(tree.root)


def read_registry_at(first: Path) -> dict[str, dict[str, object]]:
    """The registry's entries: the root's snapshot, its newest release, or this repository's.
    Also the operability bench's reader (tools/search/bench_operability.py)."""
    for root in (first, REPOSITORY):
        candidates = [root / SNAPSHOT]
        releases = sorted((root / "releases").glob("*/registry.json"), key=release_order)
        candidates += reversed(releases)
        for path in candidates:
            if path.is_file():
                try:
                    entries: dict[str, dict[str, object]] = json.loads(
                        path.read_text(encoding="utf-8")
                    )["entries"]
                except (ValueError, KeyError) as error:
                    raise EnforcerError(f"{path} is not a registry: {error}") from error
                return entries
    raise EnforcerError(f"no registry: run ./dev docs --snapshot to write {SNAPSHOT}")


def read_dev_commands(tree: Tree) -> frozenset[str]:
    return read_dev_commands_at(tree.root)


def read_dev_commands_at(root: Path) -> frozenset[str]:
    """`./dev`'s commands, read from the source of `dev_cli.py` without running it. Also the
    operability bench's reader."""
    path = root / CLI if (root / CLI).is_file() else REPOSITORY / CLI
    module = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(module):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "add_parser"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            names.add(node.args[0].value)
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict):
            if any(isinstance(t, ast.Name) and t.id.endswith("_COMMANDS") for t in node.targets):
                names |= {k.value for k in node.value.keys if isinstance(k, ast.Constant)}
    if not names:
        raise EnforcerError(f"{path}: no command of ./dev found")
    return frozenset(names)


def read_pieces(text: str) -> Iterator[tuple[int, str, bool]]:
    """Each code span and each line of a fenced block, with its line and whether it is code; and
    each link's target, which is not code."""
    fenced = False
    for number, line in enumerate(text.splitlines(), start=1):
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if fenced:
            if line.strip():
                yield number, line.strip(), True
            continue
        for span in SPAN.findall(line):
            yield number, span.strip(), True
        for target in LINK.findall(line):
            yield number, target, False


def split_words(piece: str) -> list[str]:
    try:
        return shlex.split(piece)
    except ValueError:
        return piece.split()


def is_checked_path(word: str) -> bool:
    if word.startswith(("/", "./", "~", "http:", "https:", "#", "-")) or "=" in word:
        return False
    if GENERATED.search(word):
        return False
    return bool(FILE_LIKE.match(word)) and not PLACEHOLDER.search(word)


def find_violations(context: Context) -> Iterator[Violation]:
    tree = Tree(context)
    maps = tree.files(FEATURES, ".md")
    if not maps:
        return
    registry = read_registry(tree)
    commands = read_dev_commands(tree)
    for path in maps:
        folder = Path(path).parent
        for number, piece, is_code in read_pieces(tree.read_text(path)):
            if not is_code:
                target = piece.split("#", 1)[0]
                if target and not target.startswith(("http:", "https:", "mailto:")):
                    resolved = (folder / target).as_posix()
                    if not (tree.root / folder / target).exists():
                        yield Violation(
                            "path", path, f"links to {resolved}, which does not exist", number
                        )
                continue
            yield from judge_code(tree, path, number, piece, registry, commands)


def judge_code(
    tree: Tree,
    path: str,
    number: int,
    piece: str,
    registry: dict[str, dict[str, object]],
    commands: frozenset[str],
) -> Iterator[Violation]:
    words = split_words(piece)
    for operation in ROUTE.findall(piece):
        if operation not in registry:
            yield Violation(
                "operation", path, f"names {operation}, which the registry does not hold", number
            )
    if len(words) >= 2 and words[0] == "./dev" and not words[1].startswith("-"):
        if words[1] not in commands:
            yield Violation(
                "command", path, f"names ./dev {words[1]}, which ./dev does not have", number
            )
    if len(words) >= 2 and words[0] == "missionctl" and re.fullmatch(r"[a-z_]+", words[1]):
        yield from judge_missionctl(path, number, words, registry)
    for word in words:
        word = word.split("#", 1)[0].rstrip(".,;:")
        word = re.sub(r":\d+(-\d+)?$", "", word)
        if is_checked_path(word) and not tree.exists(word):
            yield Violation("path", path, f"names {word}, which does not exist", number)


def judge_missionctl(
    path: str, number: int, words: list[str], registry: dict[str, dict[str, object]]
) -> Iterator[Violation]:
    """`missionctl <domain> <verb...>` (U16): the longest run of leading words that names an
    operation on the CLI, as `missionctl` reads them; then each flag must be one of its fields."""
    leading = []
    for word in words[1:]:
        if not re.fullmatch(r"[a-z][a-z0-9_]*", word):  # `put_secret` is judged, and refused
            break
        leading.append(word)
    operation, entry, length = "", None, 0
    for length in range(len(leading), 0, -1):
        operation = "_".join(leading[:length])
        entry = registry.get(operation)
        if entry is not None and "cli" in (entry.get("surfaces") or []):  # type: ignore[operator]
            break
        entry = None
    if entry is None:
        yield Violation(
            "operation",
            path,
            f"names missionctl {' '.join(leading)}, which the registry does not put on the CLI",
            number,
        )
        return
    extra = leading[length:]
    if len(extra) > (1 if entry.get("document_field") else 0):
        yield Violation(
            "operation",
            path,
            f"gives missionctl {operation} the words {' '.join(extra)}, which name no command",
            number,
        )
    schema = entry.get("request_schema") or {}
    fields = set((schema.get("properties") or {}) if isinstance(schema, dict) else {})
    flags = {f"--{name.replace('_', '-')}" for name in fields} | GLOBAL_FLAGS
    for word in words[1 + length :]:
        flag = word.split("=", 1)[0]
        if flag.startswith("--") and flag not in flags:
            yield Violation(
                "operation",
                path,
                f"gives missionctl {operation} the flag {flag}, which is none of its fields",
                number,
            )


if __name__ == "__main__":
    sys.exit(run_enforcer(ENFORCER, RULES, find_violations))
