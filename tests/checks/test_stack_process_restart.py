"""Defect: a retiring process keeps its listener, so the replacement cannot pass readiness."""

import socket
import subprocess
import sys
import urllib.request
from pathlib import Path
from uuid import uuid4

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/dev"))
import stack

SERVER = """
import os, signal, time
from http.server import BaseHTTPRequestHandler, HTTPServer

class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(os.environ['GENERATION'].encode())

host, port = os.environ['TEST_BIND'].split(':')
server = HTTPServer((host, int(port)), Health)
server.timeout = 0.05
stop_at = float('inf')
def stop(*_):
    global stop_at
    stop_at = time.monotonic() + 0.4
signal.signal(signal.SIGTERM, stop)
while time.monotonic() < stop_at:
    server.handle_request()
"""


def test_restart_waits_for_the_old_listener(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    monkeypatch.setattr(stack, "ROOT", tmp_path)
    module = "restart_fixture_" + uuid4().hex
    monkeypatch.setitem(stack.PROCESSES, module, (module, "TEST_BIND"))
    source = tmp_path / "src"
    source.mkdir()
    (source / f"{module}.py").write_text(SERVER, encoding="utf-8")
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        bind = f"127.0.0.1:{free.getsockname()[1]}"
    env = {"TEST_BIND": bind, "PYTHONPATH": str(source), "GENERATION": "release"}
    try:
        stack.start_process(module, env, {})
        stack.stop_process(module)
        assert not stack.is_health_answering(bind)
        stack.start_process(module, env, {"GENERATION": "fixture"})
        with urllib.request.urlopen(f"http://{bind}/healthz", timeout=2) as response:
            assert response.read() == b"fixture"
        with pytest.raises(stack.StackError, match="already has a listener"):
            stack.start_process(module, env, {})
    finally:
        stack.stop_process(module)


def test_stopping_one_checkout_preserves_another_worker(tmp_path, monkeypatch):
    module = "isolation_fixture_" + uuid4().hex
    monkeypatch.setitem(stack.PROCESSES, module, (module, "TEST_BIND"))
    workers = []
    try:
        for name in ("first", "second"):
            tree = tmp_path / name
            subprocess.run(["git", "init", "-q", str(tree)], check=True)
            source = tree / "src"
            source.mkdir()
            (source / f"{module}.py").write_text(SERVER, encoding="utf-8")
            with socket.socket() as free:
                free.bind(("127.0.0.1", 0))
                bind = f"127.0.0.1:{free.getsockname()[1]}"
            monkeypatch.setattr(stack, "ROOT", tree)
            workers.append((tree, bind))
            stack.start_process(
                module, {"TEST_BIND": bind, "PYTHONPATH": str(source), "GENERATION": name}, {}
            )
        first, second = workers
        monkeypatch.setattr(stack, "ROOT", first[0])
        stack.stop_process(module)
        assert not stack.is_health_answering(first[1])
        assert stack.is_health_answering(second[1])
    finally:
        for tree, _ in workers:
            monkeypatch.setattr(stack, "ROOT", tree)
            stack.stop_process(module)


def test_nested_legacy_checkout_does_not_belong_to_parent(tmp_path, monkeypatch):
    module = "mission_control.bootstrap.work_process"
    monkeypatch.setattr(stack, "find_tree", lambda: tmp_path)
    venv = Path(".venv") / ("Scripts/python.exe" if stack.os.name == "nt" else "bin/python")
    own = tmp_path / venv
    nested = tmp_path / ".worktrees" / "other" / venv
    lines = f'7000001 1 "{own}" -X utf8 -m {module}\n7000002 1 "{nested}" -X utf8 -m {module}\n'
    monkeypatch.setattr(
        stack.subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess([], 0, lines, "")
    )
    assert stack.find_process_ids("work") == [7000001]
