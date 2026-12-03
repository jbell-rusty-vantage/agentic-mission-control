"""Run the existing stack and recovery walk inside a dedicated clone and profile."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from uuid import UUID, uuid4

from mission_control_db_contract.disposable import find_generated_folder, find_stack_tree

ROOT = Path(__file__).resolve().parents[2]
ACTIONS = ("up", "status", "proof", "down")
WALK = (
    "tests/acceptance/test_06_provider_port_and_deep_agents_adapter.py"
    "::test_ac_2_resume_after_model"
)


def run(action: str) -> int:
    if find_stack_tree(ROOT) != ROOT:
        raise ValueError("use an independent clone, because ./dev up follows the main tree")
    folder = find_generated_folder(ROOT)
    marker = folder / "disposable-project"
    if action == "up" and not folder.exists():
        folder.mkdir(mode=0o700)
        marker.write_text(str(uuid4()), encoding="ascii")
    if not marker.is_file():
        raise ValueError("use a fresh independent clone; refusing to adopt existing stack files")
    project = f"mc-disposable-{UUID(marker.read_text(encoding='ascii'))}"
    profile = folder / "profile"
    profile.mkdir(mode=0o700, exist_ok=True)
    env = dict(os.environ)
    env.setdefault("DOCKER_CONFIG", str(Path.home() / ".docker"))
    env.update(
        COMPOSE_PROJECT_NAME=project,
        HOME=str(profile),
        USERPROFILE=str(profile),
        DEV_LEDGER_DIR=str(profile),
    )
    env.pop("DEV_POSTGRES_URL", None)
    compose = ["docker", "compose", "-f", str(ROOT / "deployments/local/compose.yaml")]
    config = json.loads(
        subprocess.check_output(
            [*compose, "config", "--format", "json", "--no-interpolate", "--no-env-resolution"],
            env=env,
        )
    )
    if config["name"] != project or any(
        v.get("external") or not v["name"].startswith(project + "_")
        for v in config["volumes"].values()
    ):
        raise ValueError("Compose project or volume does not belong to this disposable stack")
    if action == "status":
        args = ["docker", "ps", "--filter", f"label=com.docker.compose.project={project}"]
        print(project, flush=True)
    elif action == "proof":
        args = [sys.executable, "-m", "pytest", "-q", "-s", WALK]
    else:
        args = [sys.executable, str(ROOT / "tools/dev/stack.py"), action]
    return subprocess.run(args, env=env, cwd=ROOT, check=False).returncode


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="./dev disposable",
        description="In a fresh independent clone with Docker and pinned dependencies, run "
        "./dev disposable up, status, proof, then down. Read features/README.md for what it proves.",
    )
    parser.add_argument("action", choices=ACTIONS)
    try:
        return run(parser.parse_args().action)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        print(f"dev: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
