"""Crash the worker listening for this walk without giving it a shutdown callback."""

import os
import re
import shutil
import signal
import subprocess
import time
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit

from tests.acceptance.test_01_architecture import ROOT, stack_module


def kill_worker(process: str, env: dict[str, str]) -> None:
    stack = stack_module()
    assert stack.find_tree() == ROOT, "The crash walk must run in the stack-owning checkout"
    stack.refuse_another_claim()
    bind = env[stack.PROCESSES[process][1]]
    endpoint = urlsplit(f"//{bind}")
    address = ip_address(endpoint.hostname or "")
    port = endpoint.port
    assert port is not None
    candidates = set(stack.find_process_ids(process))
    if os.name == "nt":
        shell = shutil.which("pwsh") or "powershell"
        owners = subprocess.check_output(
            [
                shell,
                "-NoProfile",
                "-Command",
                f"(Get-NetTCPConnection -State Listen -LocalAddress '{address}' "
                f"-LocalPort {port}).OwningProcess",
            ],
            text=True,
        )
        candidates.intersection_update(int(line) for line in owners.split())
    else:
        sockets = subprocess.check_output(["ss", "-H", "-ltnp", f"sport = :{port}"], text=True)
        owners = {
            int(pid)
            for line in sockets.splitlines()
            if line.split()[3].rsplit(":", 1)[0].strip("[]") == str(address)
            for pid in re.findall(r"pid=(\d+)", line)
        }
        candidates = {
            pid
            for pid in candidates
            if pid in owners and (Path("/proc") / str(pid) / "cwd").resolve() == ROOT.resolve()
        }
    assert len(candidates) == 1, f"Expected one {process} worker for {bind}, found {candidates}"
    # 0 and 1 are console control events on Windows. Any other exit code calls TerminateProcess.
    os.kill(candidates.pop(), 137 if os.name == "nt" else signal.SIGKILL)
    until = time.monotonic() + 15
    while stack.has_listener(bind):
        assert time.monotonic() < until, f"{process} still listening on {bind} after crash"
        time.sleep(0.1)
