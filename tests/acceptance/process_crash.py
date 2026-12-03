"""Crash the worker listening for this walk without giving it a shutdown callback."""

import os
import shutil
import signal
import subprocess
import time
from pathlib import Path
from urllib.parse import urlsplit

from tests.acceptance.test_01_architecture import ROOT, stack_module


def kill_worker(process: str, env: dict[str, str]) -> None:
    stack = stack_module()
    bind = env[stack.PROCESSES[process][1]]
    candidates = set(stack.find_process_ids(process))
    if os.name == "nt":
        port = urlsplit(f"//{bind}").port
        shell = shutil.which("pwsh") or "powershell"
        owners = subprocess.check_output(
            [
                shell,
                "-NoProfile",
                "-Command",
                f"(Get-NetTCPConnection -State Listen -LocalPort {port}).OwningProcess",
            ],
            text=True,
        )
        candidates.intersection_update(int(line) for line in owners.split())
    else:
        candidates = {
            pid
            for pid in candidates
            if (Path("/proc") / str(pid) / "cwd").resolve() == ROOT.resolve()
        }
    assert len(candidates) == 1, f"Expected one {process} worker for {bind}, found {candidates}"
    # On Windows os.kill with exit code 1 calls TerminateProcess.
    os.kill(candidates.pop(), 1 if os.name == "nt" else signal.SIGKILL)
    until = time.monotonic() + 15
    while stack.has_listener(bind):
        assert time.monotonic() < until, f"{process} still listening on {bind} after crash"
        time.sleep(0.1)
