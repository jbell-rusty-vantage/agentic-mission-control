"""Runs one enforcer of `tools/quality/` as `__main__`: `python -P _launch.py <enforcer> [args]`.

Two enforcers of 7.3 are named as modules of the standard library are, `types` and `secrets`. A
script run as `python tools/quality/<enforcer>.py` has this folder first on `sys.path`, where its
`types.py` would stand in for the standard library's (which `re`, `enum` and `dataclasses` import)
and break every enforcer. So every enforcer is run through this file, with `-P`, which puts no
script's folder on `sys.path`: it adds this folder after the standard library and site-packages,
where the enforcers find `_enforcer`, `_tree` and each other, and nothing of the standard library
is shadowed. `enforcer_command` of `_enforcer.py` gives the command.
"""

import runpy
import sys
from pathlib import Path

FOLDER = Path(__file__).resolve().parent


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit("usage: python -P _launch.py <enforcer> [arguments]")
    name, arguments = sys.argv[1], sys.argv[2:]
    script = FOLDER / f"{name}.py"
    if name.startswith("_") or not script.is_file():
        print(f"dev: there is no enforcer {name!r} in {FOLDER}", file=sys.stderr)
        sys.exit(2)
    sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != FOLDER] + [str(FOLDER)]
    sys.argv = [str(script), *arguments]
    runpy.run_path(str(script), run_name="__main__")


if __name__ == "__main__":
    main()
