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

    # Startup may overlap the checks, but only the exact pushed revision can run F0.
    runs = [step.get("run", "") for step in job["steps"]]
    check = next(script for script in runs if "./dev check --base" in script)
    assert "git clone --quiet --no-hardlinks" in check
    assert check.index('test "$(git rev-parse HEAD)" = "$GITHUB_SHA"') < check.index("./dev up")
    assert check.index("startup=$!") < check.index("./dev check --base")
    assert check.index("./dev check --base") < check.index('wait "$startup"')
    assert 'exit "$result"' in check
    smoke = next(script for script in runs if "test_ac_1_f0_from_start_to_end" in script)
    trailers = next(script for script in runs if "./dev check commits" in script)
    assert runs.index(check) < runs.index(trailers) < runs.index(smoke)
    stop = next(step for step in job["steps"] if "./dev down" in step.get("run", ""))
    assert stop["if"] == "always()"
    for script in (check, smoke, stop["run"]):
        assert 'cd "$RUNNER_TEMP/f0"' in script

    full = yaml.safe_load((WORKFLOWS / "ci.yml").read_text(encoding="utf-8"))
    assert set(full["on"]) == {"workflow_dispatch", "schedule"}
    assert {"check", "accept", "commits"} <= set(full["jobs"])
