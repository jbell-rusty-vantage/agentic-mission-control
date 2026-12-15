"""Defect: ordinary pushes can start release qualification or exceed five runner minutes."""

from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"


def test_push_checks_have_one_five_minute_job() -> None:
    push = yaml.safe_load((WORKFLOWS / "push.yml").read_text(encoding="utf-8"))
    assert push["on"] == {"push": {"branches": ["main"]}}
    (job,) = push["jobs"].values()
    assert 0 < int(job["timeout-minutes"]) <= 5
    commands = "\n".join(step.get("run", "") for step in job["steps"])
    assert "./dev check --base" in commands
    assert "./dev check commits" in commands
    assert "test_ac_1_f0_from_start_to_end" in commands
    assert "./dev accept all" not in commands

    # Cache preparation may overlap checks. Stack startup and smoke still wait for both.
    runs = [step.get("run", "") for step in job["steps"]]
    check = next(script for script in runs if "./dev check --base" in script)
    assert "config --no-env-resolution --images" in check
    assert "docker build --file deployments/exit/Dockerfile ." in check
    assert "./dev up" not in check
    assert (
        check.index("images=$!") < check.index("./dev check --base") < check.index('wait "$images"')
    )
    assert 'exit "$result"' in check
    assert runs.index(check) < next(i for i, script in enumerate(runs) if "./dev up" in script)

    full = yaml.safe_load((WORKFLOWS / "ci.yml").read_text(encoding="utf-8"))
    assert set(full["on"]) == {"workflow_dispatch", "schedule"}
    assert {"check", "accept", "commits"} <= set(full["jobs"])
