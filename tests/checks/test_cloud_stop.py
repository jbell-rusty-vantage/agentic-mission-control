"""Defect: a detached cloud role is killed before shutdown or accepts a stale stop request."""

import os
import socket
import subprocess
import time
from pathlib import Path
from uuid import uuid4

import pytest
from tools.dev import stack

# Exercise Uvicorn, the actual -X launch option and the normal background cleanup path.
SERVER = """
import asyncio
import os
import sys
from pathlib import Path

from mission_control.bootstrap.serving import run_process
from mission_control.interfaces.http.health import Health, make_app

async def startup(request):
    if os.name == "posix":
        assert os.getsid(0) == os.getpid(), "lab role shares the launcher's session"
    return ()

async def background():
    try:
        await asyncio.Event().wait()
    finally:
        folder = Path(os.environ["MC_INSTALLATION_FILE"]).parent
        (folder / "drained").write_text(sys._xoptions["mc_dev_stop"], encoding="ascii")

health = Health()
raise SystemExit(asyncio.run(run_process(
    "api", make_app(health), os.environ["TEST_BIND"], health, startup, background
)))
"""


def test_private_stop_drains_only_the_matching_role_and_launch(tmp_path, monkeypatch):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    source = tmp_path / "src"
    source.mkdir()
    module = "drain_fixture_" + uuid4().hex
    (source / f"{module}.py").write_text(SERVER, encoding="utf-8")
    app = Path(__file__).resolve().parents[2] / "src"
    monkeypatch.setattr(stack, "ROOT", tmp_path)
    monkeypatch.setitem(stack.PROCESSES, "api", (module, "TEST_BIND"))
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        bind = f"127.0.0.1:{free.getsockname()[1]}"
    env = {
        "TEST_BIND": bind,
        "PYTHONPATH": os.pathsep.join(map(str, (source, app))),
        "MC_PRODUCTION": "false",
        "MC_INSTALLATION_FILE": str(tmp_path / "installation.yaml"),
    }
    previous = None
    try:
        for _ in range(2):
            stack.start_process("api", env, {}, control=tmp_path, detached=True)
            nonce = (tmp_path / "api.instance").read_text("ascii")
            assert nonce != previous
            (tmp_path / f"work.{nonce}.stop").touch()
            time.sleep(1.2)  # Cross a Uvicorn notify interval with only an unrelated signal.
            assert stack.is_health_answering(bind)
            stack.stop_process("api", control=tmp_path)
            assert (tmp_path / "drained").read_text("ascii") == nonce
            assert not stack.is_health_answering(bind)
            previous = nonce
    finally:
        # This unique test module belongs to this temporary checkout, even on a failed check.
        stack.stop_process("api")


def test_missing_or_ignored_shutdown_identity_cannot_force_a_stop(tmp_path, monkeypatch):
    monkeypatch.setattr(stack, "find_process_ids", lambda process: [99999999])
    monkeypatch.setattr(stack, "WAIT_SECONDS", 0)
    monkeypatch.setattr(stack.os, "kill", lambda *args: pytest.fail("unexpected signal"))
    monkeypatch.setattr(stack.subprocess, "run", lambda *args, **kwargs: pytest.fail("force stop"))
    with pytest.raises(stack.StackError, match="shutdown identity"):
        stack.stop_process("api", control=tmp_path)
    stack.write_private(tmp_path / "api.instance", uuid4().hex)
    with pytest.raises(stack.StackError, match="did not stop"):
        stack.stop_process("api", control=tmp_path)
