"""What the enforcers that read the tree read: its files, but the waiting list's and the planted
violations' (specification 02, sections 7.1 and 7.3).

An enforcer reads every path of the root but the paths of the waiting list and `tests/enforcers/`.
The files of a root that is the top of a Git working tree are the files of its index that are on
disk; the files of any other root, such as a planted tree, are every file under it. Standard
library only, like every enforcer. This file is not an enforcer.
"""

from __future__ import annotations

import ast
import os
import re
import shutil
import subprocess
import tomllib
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path, PurePosixPath

from _enforcer import Context, EnforcerError
from waiting import LIST as WAITING_LIST
from waiting import parse_list

REPOSITORY = Path(__file__).resolve().parents[2]
PLANTED = "tests/enforcers"
SOURCE = "src/mission_control"
# The five layers of 7.1, in their order: a layer imports none after it (`imports.layer`).
LAYERS = ("domain", "application", "adapters", "interfaces", "bootstrap")
IGNORED_PARTS = frozenset({".git", "__pycache__", ".mypy_cache", ".ruff_cache", ".pytest_cache"})


@dataclass
class Tree:
    """The files of one run's root, and what the waiting list says of each."""

    context: Context
    skip_waiting: bool = True
    _parsed: dict[str, ast.Module] = field(default_factory=dict)

    @property
    def root(self) -> Path:
        return self.context.root

    @cached_property
    def waiting(self) -> tuple[str, ...]:
        """The `path` of every entry of the root's waiting list; none when it has no list."""
        if not self.skip_waiting or not (self.root / WAITING_LIST).is_file():
            return ()
        text = (self.root / WAITING_LIST).read_text(encoding="utf-8")
        return tuple(entry.path for entry in parse_list(text, WAITING_LIST))

    def is_waiting(self, path: str) -> bool:
        return any(path == entry or path.startswith(entry + "/") for entry in self.waiting)

    def is_read(self, path: str) -> bool:
        """True when an enforcer reads the path: it is off the waiting list and outside the
        planted violations."""
        return not path.startswith(PLANTED + "/") and not self.is_waiting(path)

    @cached_property
    def every_file(self) -> tuple[str, ...]:
        """Every file of the root, in path order: the index's files on disk in a Git working
        tree, otherwise every file under the root."""
        if self.context.is_repository():
            listed = self.context.run_git("ls-files", "-z").split("\0")
            return tuple(sorted(p for p in listed if p and (self.root / p).is_file()))
        found = []
        for path in self.root.rglob("*"):
            relative = path.relative_to(self.root)
            if path.is_file() and not IGNORED_PARTS.intersection(relative.parts):
                found.append(relative.as_posix())
        return tuple(sorted(found))

    def files(self, under: str = "", suffix: str = "") -> list[str]:
        """The files an enforcer reads under a folder (or everywhere), ending with `suffix`."""
        prefix = under.rstrip("/") + "/" if under else ""
        return [
            path
            for path in self.every_file
            if path.startswith(prefix) and path.endswith(suffix) and self.is_read(path)
        ]

    def exists(self, path: str) -> bool:
        return (self.root / path).exists()

    def read_text(self, path: str) -> str:
        try:
            return (self.root / path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as error:
            raise EnforcerError(f"{path} cannot be read: {error}") from error

    def parse(self, path: str) -> ast.Module:
        """A Python file's tree; EnforcerError when it does not parse (`lint` names why)."""
        if path not in self._parsed:
            try:
                self._parsed[path] = ast.parse(self.read_text(path), filename=path)
            except SyntaxError as error:
                where = f"{path}:{error.lineno}"
                raise EnforcerError(f"{where}: does not parse: {error.msg}") from error
        return self._parsed[path]

    def read_toml(self, path: str) -> dict[str, object]:
        """A data file of 7.3; EnforcerError, so exit 2, when it is absent or does not parse."""
        if not (self.root / path).is_file():
            raise EnforcerError(f"{path}: the data file is missing")
        try:
            return tomllib.loads(self.read_text(path))
        except tomllib.TOMLDecodeError as error:
            raise EnforcerError(f"{path}: does not parse: {error}") from error


def module_of(path: str) -> str | None:
    """The dotted module a file under `src/` is, or None for a file elsewhere."""
    pure = PurePosixPath(path)
    if pure.parts[:1] != ("src",) or pure.suffix != ".py":
        return None
    parts = list(pure.with_suffix("").parts[1:])
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def path_of(module: str) -> str:
    """The path under `src/` that a dotted module of Mission Control names, as a folder prefix."""
    return "src/" + module.replace(".", "/")


@dataclass(frozen=True)
class Import:
    """One imported module, absolute and dotted, and the line that imports it."""

    module: str
    line: int


def read_imports(tree: ast.Module, path: str) -> Iterator[Import]:
    """Every module a file imports, relative imports made absolute. For `from a import b`, both
    `a` and `a.b` are given: `b` may be a module of `a`, and a rule on paths matches either."""
    package = (module_of(path) or "").split(".")
    if not path.endswith("__init__.py"):
        package = package[:-1]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield Import(alias.name, node.lineno)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package[: len(package) - node.level + 1]
                stem = ".".join([*base, node.module] if node.module else base)
            else:
                stem = node.module or ""
            yield Import(stem, node.lineno)
            for alias in node.names:
                if alias.name != "*":
                    yield Import(f"{stem}.{alias.name}", node.lineno)


def is_docstring(node: ast.AST, parents: dict[ast.AST, ast.AST]) -> bool:
    parent = parents.get(node)
    if not isinstance(parent, ast.Expr):
        return False
    owner = parents.get(parent)
    body = getattr(owner, "body", None)
    return isinstance(body, list) and bool(body) and body[0] is parent


def map_parents(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    return {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}


def read_strings(tree: ast.Module) -> Iterator[tuple[str, int]]:
    """Every string constant of a file but its docstrings, with its line: a plain string, a part
    of an f-string, and a part of a concatenation (each a constant of its own)."""
    parents = map_parents(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if not is_docstring(node, parents):
                yield node.value, node.lineno


def declared_names(tree: ast.Module) -> Iterator[tuple[str, int]]:
    """Every name the file declares, with its line: functions, classes, arguments, and the
    targets of an assignment, a loop, a `with` and a comprehension, and an attribute assigned."""
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            yield node.name, node.lineno
        elif isinstance(node, ast.arg):
            yield node.arg, node.lineno
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            yield node.id, node.lineno
        elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store):
            yield node.attr, node.lineno


def split_words(name: str) -> list[str]:
    """A name's lower-case words: split at `_`, `-` and any other mark, and a CamelCase name at
    each capital letter (02, 5.5)."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", name)
    return [word.lower() for word in re.split(r"[^A-Za-z0-9]+", spaced) if word]


def holds_word(words: list[str], word: str, excepts: tuple[str, ...] = ()) -> bool:
    """True when the words of `word` (joined by `_`) stand next to each other, in order, among
    `words`, the last also with an `s`, outside every place an `except` sequence stands (5.5)."""
    target = word.split("_")
    blocked: set[int] = set()
    for sequence in excepts:
        parts = sequence.split("_")
        for start in range(len(words) - len(parts) + 1):
            if words[start : start + len(parts)] == parts:
                blocked.update(range(start, start + len(parts)))
    for start in range(len(words) - len(target) + 1):
        window = words[start : start + len(target)]
        if blocked.intersection(range(start, start + len(target))):
            continue
        if window[:-1] == target[:-1] and window[-1] in (target[-1], target[-1] + "s"):
            return True
    return False


def camel_case(snake: str) -> str:
    return "".join(word.capitalize() for word in snake.split("_"))


def run_tool(tool: str, args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    """A tool of the repository's environment, pinned in `uv.lock`, run in `cwd` (`uv run`)."""
    uv = shutil.which("uv")
    if uv is None:
        raise EnforcerError(f"{tool} runs in the repository's environment, and uv is not on PATH")
    environment = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
    return subprocess.run(
        [uv, "run", "--no-sync", "--project", str(REPOSITORY), tool, *args],
        cwd=cwd,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def in_chunks(items: list[str], size: int = 100) -> Iterator[list[str]]:
    """A long list of paths in parts, so that no command line is too long for Windows."""
    for start in range(0, len(items), size):
        yield items[start : start + size]
