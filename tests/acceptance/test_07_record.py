"""Real-stack walks of 07 §18.3, run by ./dev accept 07-record."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from tests.acceptance.test_01_architecture import (
    HEALTH,
    ROOT,
    bearer,
    owner_token,
    read_env,
    run_dev,
    show_status,
    stack_module,
)

from mission_control_db_contract.disposable import find_generated_folder

CRITERIA = (
    "AC-1",
    "AC-2",
    "AC-3",
    "AC-4",
    "AC-5",
    "AC-6",
    "AC-7",
    "AC-8",
    "AC-9",
    "AC-10",
    "AC-11",
)


def _start_refused(process: str, env: Mapping[str, str], stack: Any) -> dict[str, Any]:
    """Read only this attempt's log and sample the health endpoint until restart exits."""
    log = find_generated_folder(ROOT) / "logs" / f"{process}.log"
    offset = log.stat().st_size if log.exists() else 0
    bind = env[stack.PROCESSES[process][1]]
    with ThreadPoolExecutor(max_workers=1) as executor:
        restart = executor.submit(run_dev, "restart", process)
        while not restart.done():
            assert not stack.is_health_answering(bind), f"{process} answered 200"
            time.sleep(0.1)
        done = restart.result()
    assert done.returncode == 1, (done.stdout, done.stderr)
    assert f"{process} exited with status 1" in done.stderr
    with log.open("rb") as stream:
        stream.seek(offset)
        envelopes = [
            json.loads(line) for line in stream if line.startswith(b"{") and b'"refusals"' in line
        ]
    (envelope,) = envelopes
    (refusal,) = envelope["refusals"]
    return refusal


def test_ac_6_start_without_object_storage() -> None:
    env, stack = read_env(), stack_module()
    stack.refuse_another_claim()
    stopped = False
    try:
        for process in stack.PROCESSES:
            stack.stop_process(process)
        stack.compose("stop", "object-storage")
        stopped = True
        for process in ("api", "work"):
            refusal = _start_refused(process, env, stack)
            assert (refusal["code"], refusal["reason"]) == ("STORE_UNAVAILABLE", "object_storage")
            assert refusal["why"] == (
                f"The custody bucket `{env['MC_OBJECT_STORAGE_BUCKET']}` "
                f"at `{env['MC_OBJECT_STORAGE_URL']}` did not answer."
            )
        for process in ("scheduler", "ingress"):
            done = run_dev("restart", process)
            assert done.returncode == 0, done.stderr
            assert stack.is_health_answering(env[stack.PROCESSES[process][1]])
        stack.compose("start", "object-storage")
        stopped = False

        if os.name == "posix":
            key = Path(env["MC_OBJECT_STORAGE_ACCESS_KEY_FILE"])
            try:
                key.chmod(0o644)
                refusal = _start_refused("work", env, stack)
                assert (refusal["code"], refusal["reason"]) == ("REQUEST_INVALID", "wrong_type")
                assert "MC_OBJECT_STORAGE_ACCESS_KEY_FILE" in refusal["why"]
            finally:
                key.chmod(0o600)

        done = run_dev("up")
        assert done.returncode == 0, done.stderr
        assert all(stack.is_health_answering(env[name]) for name in HEALTH)
        stack.compose("stop", "object-storage")
        stopped = True
        response = show_status(env, **bearer(owner_token(env)))
        assert response.status_code == 200
        assert response.json()["reply"]["reachable"]["object_storage"] is False
    finally:
        if stopped:
            stack.compose("start", "object-storage")
        restored = run_dev("up")
        assert restored.returncode == 0, restored.stderr
