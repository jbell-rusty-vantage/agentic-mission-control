"""Generate the code map with the same renderer as the normal documents gate."""

import subprocess
import sys
from pathlib import Path

from toolchain import find_uv

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "quality"))

from _enforcer import Context, EnforcerError
from documents import (
    CODE_MAP,
    MODULES,
    find_violations,
    read_modules,
    render_code_map,
)


def docs(root: Path, check: bool) -> int:
    uv = find_uv()
    if uv is None:
        return 2
    target = root / ".generated" / "registry.json"
    if target.exists() or (root / "src/mission_control").is_dir():
        target.parent.mkdir(parents=True, exist_ok=True)
        command = [
            uv,
            "run",
            "--no-sync",
            "python",
            str(Path(__file__).with_name("registry_snapshot.py")),
            str(target),
        ]
        if check:
            command.append("--check")
        status = subprocess.run(command, cwd=Path(__file__).resolve().parents[2], check=False)
        if status.returncode:
            return status.returncode
    try:
        if check:
            failed = False
            for violation in find_violations(Context(root, None, None)):
                print(violation.render("documents"))
                failed = True
            return int(failed)
        entries = read_modules((root / MODULES).read_text(encoding="utf-8"))
        (root / CODE_MAP).write_text(render_code_map(entries), encoding="utf-8", newline="\n")
    except (OSError, EnforcerError) as error:
        print(f"dev docs: {error}")
        return 2
    return 0
