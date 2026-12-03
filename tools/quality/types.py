"""The Types enforcer: the type checker passes on `src` and `packages`, in strict mode (02, 5.15,
7.3; FV-D135 EM-37, the rank "types").

    ./dev check types [--root <path>]

- `check`: mypy, pinned in `uv.lock` and run in the repository's environment with `--strict`, fails
  on a Python file off the waiting list: under `src`, run in the root with the root's configuration;
  under each `packages/<package>/src`, run in that package's folder with its own. What a waiting
  module gives is untyped, so a call into one is no error in the caller (7.1): each run reads a
  configuration written for it, the `[tool.mypy]` of the folder's `pyproject.toml` (its settings,
  plugins and overrides) and one override more, `follow_imports = "skip"` for every waiting module
  under `src` or a `packages/<package>/src` (a waiting folder as `<module>` and `<module>.*`), so
  that mypy reads none of them and types what they give as `Any`. An error mypy reports in a
  waiting file is not this rule's either. The rule binds, not the tool.
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
import tomllib
from collections.abc import Iterator
from pathlib import Path, PurePosixPath

from _enforcer import Context, EnforcerError, Violation, run_enforcer
from _tree import Tree, run_tool

ENFORCER = "types"
RULES = ("check",)
# mypy's line: `<path>:<line>: error: <message>  [<code>]`.
ERROR_LINE = re.compile(r"^(?P<path>.+?):(?P<line>[0-9]+): error: (?P<what>.+)$")
OPTIONS = [
    "--strict",
    "--no-error-summary",
    "--no-pretty",
    "--no-color-output",
    "--show-error-codes",
]
# The files mypy reads before `pyproject.toml`; the configuration written for a run carries over
# `pyproject.toml`'s alone, so a folder holding one of these cannot be run as it says.
FIRST_CONFIGURATIONS = ("mypy.ini", ".mypy.ini")


def waiting_modules(tree: Tree) -> list[str]:
    """The modules mypy is told to skip: each waiting `.py` file under `src` or a
    `packages/<package>/src`, as its dotted module (a package's `__init__.py` as the package), and
    each waiting folder there, as its module and every module under it (`<module>.*`)."""
    found: set[str] = set()
    for entry in tree.waiting:
        parts = PurePosixPath(entry).parts
        if parts[:1] == ("src",):
            names = list(parts[1:])
        elif parts[:1] == ("packages",) and parts[2:3] == ("src",):
            names = list(parts[3:])
        else:
            continue
        if not names:  # all of a `src` waits: no file of it is run
            continue
        if entry.endswith(".py"):
            names[-1] = names[-1].removesuffix(".py")
            if names[-1] == "__init__":
                names.pop()
            if names:
                found.add(".".join(names))
        elif (tree.root / entry).is_dir():
            module = ".".join(names)
            found.update((module, f"{module}.*"))
    return sorted(found)


def read_settings(folder: Path, prefix: str) -> dict[str, object]:
    """The `[tool.mypy]` table of the folder's `pyproject.toml`; empty when it has none."""
    for name in FIRST_CONFIGURATIONS:
        if (folder / name).is_file():
            raise EnforcerError(f"{prefix}{name}: mypy's configuration is read from pyproject.toml")
    path = folder / "pyproject.toml"
    if not path.is_file():
        return {}
    try:
        tool = tomllib.loads(path.read_text(encoding="utf-8")).get("tool", {})
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise EnforcerError(f"{prefix}pyproject.toml does not parse: {error}") from error
    settings = tool.get("mypy", {}) if isinstance(tool, dict) else {}
    if not isinstance(settings, dict):
        raise EnforcerError(f"{prefix}pyproject.toml: [tool.mypy] is not a table")
    return dict(settings)


def place_plugin(plugin: str, folder: Path) -> str:
    """A plugin as mypy finds it from a configuration outside the folder: a path to a `.py` file
    (`<path>[:<function>]`) is relative to the configuration's folder, so it is made absolute."""
    path, function = plugin, ""
    if ":" in Path(plugin).name:
        path, function = plugin.rsplit(":", 1)
        function = f":{function}"
    return (str(folder / path) if path.endswith(".py") else path) + function


def write_toml(value: object, prefix: str) -> str:
    """One value of mypy's configuration in TOML (a JSON string is a TOML basic string)."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float | str):
        return json.dumps(value)
    if isinstance(value, list):
        return "[" + ", ".join(write_toml(item, prefix) for item in value) + "]"
    if isinstance(value, dict):
        return "{" + ", ".join(write_pairs(value, prefix)) + "}"
    raise EnforcerError(f"{prefix}pyproject.toml: [tool.mypy] holds {value!r}, not carried over")


def write_configuration(folder: Path, prefix: str, skipped: list[str], target: Path) -> None:
    """The configuration of one run: the folder's `[tool.mypy]`, and `follow_imports = "skip"`
    for the waiting modules (`skipped`)."""
    settings = read_settings(folder, prefix)
    overrides = settings.pop("overrides", [])
    if not isinstance(overrides, list) or not all(isinstance(o, dict) for o in overrides):
        raise EnforcerError(f"{prefix}pyproject.toml: [[tool.mypy.overrides]] is not tables")
    plugins = settings.get("plugins")
    if isinstance(plugins, str):
        plugins = [plugin.strip() for plugin in plugins.split(",") if plugin.strip()]
    if isinstance(plugins, list):
        settings["plugins"] = [place_plugin(str(plugin), folder) for plugin in plugins]
    if skipped:
        overrides = [*overrides, {"module": skipped, "follow_imports": "skip"}]
    lines = ["[tool.mypy]", *write_pairs(settings, prefix)]
    for override in overrides:
        lines += ["", "[[tool.mypy.overrides]]", *write_pairs(override, prefix)]
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_pairs(table: dict[str, object], prefix: str) -> list[str]:
    return [f"{json.dumps(key)} = {write_toml(value, prefix)}" for key, value in table.items()]


def run_mypy(
    folder: Path, files: list[str], prefix: str, configuration: Path
) -> Iterator[Violation]:
    """mypy on `files` (relative to `folder`) with the run's `configuration`; each error in one of
    them, its path from the root (`prefix` and the path mypy gives)."""
    done = run_tool("mypy", [*OPTIONS, "--config-file", str(configuration), *files], folder)
    if done.returncode not in (0, 1):
        said = (done.stderr or done.stdout).strip()
        raise EnforcerError(f"mypy exited {done.returncode} in {prefix or '.'}: {said}")
    errors = [m for m in map(ERROR_LINE.match, done.stdout.splitlines()) if m]
    if done.returncode == 1 and not errors:  # mypy failed, and said nothing this rule can read
        said = (done.stdout + done.stderr).strip().splitlines()
        raise EnforcerError(f"mypy exited 1 with no error line read: {said[-1:]}")
    checked = set(files)
    for match in errors:
        path = match["path"].replace("\\", "/")
        if path in checked:  # an error in a waiting file is not this rule's (7.1)
            yield Violation("check", prefix + path, match["what"].strip(), int(match["line"]))


def find_violations(context: Context) -> Iterator[Violation]:
    tree = Tree(context)
    runs: list[tuple[str, list[str]]] = []
    files = tree.files("src", ".py")
    if files:
        runs.append(("", files))
    packages: dict[str, list[str]] = {}
    for path in tree.files("packages", ".py"):
        parts = PurePosixPath(path).parts
        if len(parts) > 3 and parts[2] == "src":
            packages.setdefault("/".join(parts[:2]), []).append("/".join(parts[2:]))
    runs += [(f"{package}/", own) for package, own in sorted(packages.items())]
    if not runs:
        return
    skipped = waiting_modules(tree)
    with tempfile.TemporaryDirectory(prefix="types-") as temporary:
        for number, (prefix, own) in enumerate(runs):
            folder = tree.root / prefix if prefix else tree.root
            configuration = Path(temporary) / f"mypy-{number}.toml"
            write_configuration(folder, prefix, skipped, configuration)
            yield from run_mypy(folder, own, prefix, configuration)


if __name__ == "__main__":
    sys.exit(run_enforcer(ENFORCER, RULES, find_violations))
