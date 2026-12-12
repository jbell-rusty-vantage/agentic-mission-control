"""Restricted terminal for a fresh model caller. Only the installed missionctl can run."""

import hmac
import json
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FLAGS = {
    "catalog_orient": (),
    "catalog_find": ("query", "kind", "provider", "limit", "after", "stamp"),
    "catalog_describe": ("ref", "stamp", "offset"),
    "workflow_fit": ("stage", "stamp"),
    "workflow_compose": ("workflow_id",),
}
TOOL = {
    "name": "missionctl",
    "description": (
        "Run the installed missionctl CLI against the scoped API. "
        "catalog_orient takes no flags. catalog_find takes query and optional kind, provider, "
        "limit, after, stamp. catalog_describe takes ref, stamp and optional offset. workflow_fit "
        "takes stage and optional stamp. workflow_compose takes optional workflow_id. Supply the "
        "complete manifest on stdin for workflow_fit and workflow_compose."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "command": {"type": "string", "enum": list(FLAGS)},
            "flags": {"type": "object", "additionalProperties": {"type": ["string", "integer"]}},
            "stdin": {"type": "string"},
        },
        "required": ["command"],
        "additionalProperties": False,
    },
}


def execute(executable, home, args):
    command = args["command"]
    flags = args.get("flags", {})
    if command not in FLAGS or not isinstance(flags, dict) or set(flags) - set(FLAGS[command]):
        raise ValueError("Unsupported command or flags")
    document = args.get("stdin", "")
    if not isinstance(document, str) or bool(document) != (
        command in {"workflow_compose", "workflow_fit"}
    ):
        raise ValueError("Only workflow_fit and workflow_compose take a manifest on stdin")
    # missionctl's command is the operation's words: catalog_find is `missionctl catalog find`.
    argv = [*command.split("_"), "--json"]
    for name, value in flags.items():
        if type(value) not in (int, str):
            raise ValueError("Flag values must be strings or integers")
        argv.append(f"--{name.replace('_', '-')}={value}")
    if document:
        argv.append("-")
    env = {
        key: os.environ[key]
        for key in ("SystemRoot", "WINDIR", "TEMP", "TMP", "PATH")
        if key in os.environ
    }
    env.update(HOME=str(home), USERPROFILE=str(home), PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    result = subprocess.run(
        [str(executable), *argv],
        input=document.encode(),
        cwd=home,
        env=env,
        capture_output=True,
        timeout=110,
        check=False,
    )
    return {
        "argv": ["missionctl", *argv],
        "stdin": document,
        "exit": result.returncode,
        "stdout": result.stdout.decode("utf-8"),
        "stderr": result.stderr.decode("utf-8", "replace"),
    }


def terminal(executable, home, token, destination, bearer):
    gate = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            if self.path != "/mcp" or not hmac.compare_digest(
                self.headers.get("Authorization", ""), "Bearer " + token
            ):
                self.send_error(403)
                return
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= 4_000_000:
                self.send_error(413)
                return
            msg = json.loads(self.rfile.read(length))
            if "id" not in msg:
                self.send_response(202)
                self.end_headers()
                return
            method = msg.get("method")
            reply = {"jsonrpc": "2.0", "id": msg["id"]}
            try:
                if method == "initialize":
                    result = {
                        "protocolVersion": msg["params"]["protocolVersion"],
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "missionctl-terminal", "version": "1"},
                    }
                elif method == "tools/list":
                    result = {"tools": [TOOL]}
                elif method == "tools/call" and msg["params"]["name"] == "missionctl":
                    args = msg["params"]["arguments"]
                    run = execute(executable, home, args)
                    line = (
                        json.dumps({"arguments": args, **run})
                        .replace(token, "[redacted]")
                        .replace(bearer, "[redacted]")
                    )
                    run = json.loads(line)
                    with gate, destination.open("a", encoding="utf-8") as trace:
                        trace.write(line + "\n")
                    result = {
                        "content": [{"type": "text", "text": run["stdout"] or run["stderr"]}],
                        "isError": bool(run["exit"]),
                    }
                else:
                    raise ValueError("Unknown terminal operation")
                reply["result"] = result
            except (KeyError, TypeError, ValueError, OSError, subprocess.TimeoutExpired) as exc:
                reply["error"] = {"code": -32602, "message": str(exc)}
            data = json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    return ThreadingHTTPServer(("127.0.0.1", 0), Handler)
