"""Launch the operator-local OpenAI provider from missionctl in its own environment."""

import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path


def run_openai(words: Sequence[str]) -> int:
    """Keep the direct SDK independent of the workflow provider's dependency pins."""
    project = Path(__file__).resolve().parents[4] / "packages" / "mission-control-openai"
    if (project / "uv.lock").is_file() and (runner := shutil.which("uv")):
        command = [
            runner,
            "run",
            "--locked",
            "--project",
            str(project),
            "--no-env-file",
            "--",
            "python",
            "-I",
            "-m",
            "mc_openai",
        ]
    elif executable := shutil.which("mc-openai"):
        command = [executable]
    else:
        print(
            "Install mission-control-openai as an isolated tool or run with uv from the checkout.",
            file=sys.stderr,
        )
        return 3
    return subprocess.run([*command, *words], check=False).returncode
