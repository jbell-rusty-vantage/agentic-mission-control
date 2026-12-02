"""SD-52: splitting out the built authoring path must preserve the hold on new application files."""

import subprocess
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_each_application_path_has_an_sd_52_owner() -> None:
    rows = tomllib.loads((ROOT / "directives.toml").read_text(encoding="utf-8"))["directive"]
    paths = {path for row in rows if row["id"] == "SD-52" for path in row["paths"]}
    # SD-52 registers file names and recursive folder prefixes.
    folders = tuple(path.removesuffix("**") for path in paths if path.endswith("/**"))
    listed = (
        subprocess.check_output(
            [
                "git",
                "ls-files",
                "--cached",
                "--others",
                "--exclude-standard",
                "-z",
                "--",
                "src/mission_control/application",
            ],
            cwd=ROOT,
        )
        .decode()
        .split("\0")
    )
    missing = [
        path for path in listed if path and path not in paths and not path.startswith(folders)
    ]
    assert not missing, f"Register a bounded read or retain the deferred SD-52 hold for {missing}"
