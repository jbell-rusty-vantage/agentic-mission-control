"""Run an optional checkout-local, read-only Codex commit review with the shared rubric."""

from __future__ import annotations

import argparse
import os
import subprocess
from pathlib import Path

import commit_owed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("commit")
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    if os.environ.get("DEV_SECOND_PASS", "").lower() == "off" or os.environ.get(
        "DEV_SECOND_PASS_CHILD"
    ):
        return 0
    repo = Path.cwd()
    sha = commit_owed.git(
        repo, "rev-parse", "--verify", "--end-of-options", args.commit + "^{commit}"
    ).strip()
    if not sha:
        parser.error("commit does not resolve")
    message = commit_owed.git(repo, "show", "-s", "--format=%B", sha)
    if commit_owed.SKIP_TRAILER.search(message):
        return 0
    rubric = Path(__file__).with_name("review_criteria.md").read_text(encoding="utf-8")
    prompt = f"{rubric}\n\nReview commit {sha} in {repo}. Report findings only.\n"
    command = [
        "codex",
        "-a",
        "never",
        "exec",
        "--ephemeral",
        "--disable",
        "hooks",
        "--sandbox",
        "read-only",
        "-m",
        "gpt-6.2-astra",
        "-o",
        str(args.report),
        "-",
    ]
    return subprocess.run(command, input=prompt, encoding="utf-8", check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
