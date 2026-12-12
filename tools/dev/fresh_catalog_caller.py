"""Launch a clean Codex process with the published skill and an agent-scoped MCP profile."""

import argparse
import hashlib
import hmac
import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from fresh_catalog_caller_cli import terminal
from fresh_catalog_caller_compare import compare, verify_cli

IMAGE = "mc-codex-fixture:0.172.0"
MODEL = "gpt-6.2-astra"
REQUIRED = {
    "catalog_orient",
    "catalog_find",
    "catalog_describe",
    "workflow_fit",
    "workflow_compose",
    "launch_submit",
}
ALLOWED = REQUIRED | {"workflow_validate", "catalog_show", "catalog_list", "system_status"}
DISCOVERY = {"tools/list", "catalog_orient", "catalog_find", "catalog_describe", "workflow_fit"}
DISABLE = (
    "shell_tool",
    "unified_exec",
    "apps",
    "plugins",
    "computer_use",
    "browser_use",
    "in_app_browser",
    "browser_use_external",
    "view_image",
    "image_generation",
    "hooks",
    "skill_mcp_dependency_install",
    "tool_suggest",
    "multi_agent",
)


def rpc(url, token, method, params):
    message = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    request = urllib.request.Request(
        url,
        json.dumps(message).encode(),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        },
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.load(response)["result"]


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2), encoding="utf-8")


def witness(endpoint, token, destination):
    """Record the client's actual MCP messages. Only the fixed upstream builds replies."""
    gate = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def dispatch(self):
            if self.path != "/mcp" or not hmac.compare_digest(
                self.headers.get("Authorization", ""), "Bearer " + token
            ):
                self.send_error(403)
                return
            length = int(self.headers.get("Content-Length", 0))
            if not 0 <= length <= 4_000_000:
                self.send_error(413)
                return
            payload = self.rfile.read(length)
            headers = {
                key: val
                for key, val in self.headers.items()
                if key.lower() not in {"host", "connection", "content-length"}
            }
            transport = (
                http.client.HTTPSConnection
                if endpoint.scheme == "https"
                else http.client.HTTPConnection
            )
            upstream = transport(endpoint.hostname, endpoint.port, timeout=90)
            try:
                upstream.request(
                    self.command, endpoint.path.rstrip("/") + "/mcp", body=payload, headers=headers
                )
                response = upstream.getresponse()
                result = response.read()
                entry = {
                    "method": self.command,
                    "status": response.status,
                    "request": json.loads(payload) if payload else None,
                    "response": json.loads(result) if result.startswith(b"{") else None,
                    "response_sha256": hashlib.sha256(result).hexdigest(),
                }
                line = json.dumps(entry, ensure_ascii=False).replace(token, "[redacted]")
                with gate, destination.open("a", encoding="utf-8") as trace:
                    trace.write(line + "\n")
                self.send_response(response.status)
                for key, value in response.getheaders():
                    if key.lower() not in {"connection", "content-length", "transfer-encoding"}:
                        self.send_header(key, value)
                self.send_header("Content-Length", str(len(result)))
                self.end_headers()
                self.wfile.write(result)
            finally:
                upstream.close()

        do_POST = dispatch  # noqa: N815 (BaseHTTPRequestHandler method dispatch)
        do_GET = dispatch  # noqa: N815 (BaseHTTPRequestHandler method dispatch)
        do_DELETE = dispatch  # noqa: N815 (BaseHTTPRequestHandler method dispatch)

    return ThreadingHTTPServer(("127.0.0.1", 0), Handler)


def verify(trace):
    """Require client-side discovery and a pending submission of the exact passed lock."""
    seen = set()
    checked = {}
    caller = None
    for line in trace.read_text(encoding="utf-8").splitlines():
        entry = json.loads(line)
        request = entry["request"] or {}
        response = entry["response"] or {}
        if entry["status"] != 200 or response.get("id") != request.get("id"):
            continue
        result = response.get("result") or {}
        if request.get("method") == "tools/list":
            if REQUIRED <= {tool["name"] for tool in result.get("tools", [])} <= ALLOWED:
                seen.add("tools/list")
            continue
        if request.get("method") != "tools/call" or result.get("isError"):
            continue
        params = request["params"]
        name = params["name"]
        args = params["arguments"]
        envelope = result.get("structuredContent") or {}
        reply = envelope.get("reply")
        if not isinstance(reply, dict):
            continue
        if name == "catalog_orient" and reply.get("stamp") and reply.get("caller"):
            caller = reply["caller"]
            seen.add(name)
        if name == "catalog_find" and reply.get("results"):
            seen.add(name)
        component = reply.get("component") or {}
        if name == "catalog_describe" and component.get("ref") == args.get("ref"):
            seen.add(name)
        if name == "workflow_fit" and any(
            row["outcome"] == "fits" for row in reply.get("lines", [])
        ):
            seen.add(name)
        check = reply.get("check") or {}
        if name == "workflow_compose" and reply.get("outcome") == "passed" and check.get("lock"):
            key = (check["workflow_id"], check["lock"]["hash"], args["manifest"])
            checked[key] = check["check_result"]
        if name == "launch_submit" and reply.get("approval_state") == "pending":
            key = (args["workflow_id"], args["lock_hash"], args["manifest"])
            if (
                key in checked
                and seen == DISCOVERY
                and reply.get("workflow_id") == key[0]
                and reply.get("run_id")
                and reply.get("approval_id")
                and reply.get("configuration_hash")
            ):
                return {
                    "caller": caller,
                    "check_result": checked[key],
                    "lock_hash": key[1],
                    **{
                        field: reply[field]
                        for field in (
                            "workflow_id",
                            "run_id",
                            "approval_id",
                            "approval_state",
                            "configuration_hash",
                        )
                    },
                }
    raise ValueError(
        "The wire trace has no pending submission matching a passed check and discovery."
    )


def launch(skill, profile, out, brief, cli_cache, timeout, surface, executable, two_stage):
    auth = json.loads(profile.read_bytes())
    endpoint = urlsplit(auth["server"])
    if (
        auth["kind"] != "agent"
        or not endpoint.hostname
        or not (
            endpoint.scheme == "https"
            or (endpoint.scheme == "http" and endpoint.hostname == "127.0.0.1")
        )
        or endpoint.query
        or endpoint.fragment
        or endpoint.username
        or endpoint.password
    ):
        raise ValueError("An agent profile for a loopback HTTP or HTTPS installation is required")
    service = auth["server"].rstrip("/") + "/mcp"
    token = auth["token"]
    if surface == "mcp":
        initialize = rpc(
            service,
            token,
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "operator-preflight", "version": "1"},
            },
        )
        listing = rpc(service, token, "tools/list", {})
        names = {tool["name"] for tool in listing["tools"]}
        if not REQUIRED <= names <= ALLOWED:
            raise RuntimeError(f"Unexpected coordinator operation scope: {sorted(names)}")
    else:
        if not executable or not executable.is_file():
            raise ValueError("Supply --missionctl with the installed missionctl executable")
        initialize = {"terminal": "installed missionctl", "executable": str(executable)}
        names = {"missionctl"}
    out.mkdir(parents=True, exist_ok=False)
    write_json(out / "preflight.json", {"initialize": initialize, "tools": sorted(names)})
    # The installed skill and its generated schema are the only accompanying authoring material.
    files = [
        skill / "SKILL.md",
        skill / "references/operations.md",
        skill / "references/manifest-schema.json",
    ]
    body = "\n\n".join(path.read_text(encoding="utf-8") for path in files)
    prompt = brief + "\n\n<installed_skill>\n" + body + "\n</installed_skill>"
    if two_stage:
        prompt += "\nFollow the two-stage discovery comparison procedure in the installed skill."
    name = "mc-caller-" + uuid.uuid4().hex
    if surface == "cli":
        home = skill.parents[1]
        folder = home / ".missionctl"
        folder.mkdir()
        shutil.copyfile(profile, folder / "caller.json")
        token = uuid.uuid4().hex
        observer = terminal(executable, home, token, out / "missionctl.jsonl", auth["token"])
        prompt += (
            "\nUse the missionctl terminal for all operations. Stop after workflow_compose passes."
        )
    else:
        observer = witness(endpoint, token, out / "coordinator-mcp.jsonl")
    relay_port = observer.server_address[1]
    cmd = [
        "docker",
        "run",
        "--pull=never",
        "--rm",
        "--name",
        name,
        "-i",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--pids-limit=160",
        "--tmpfs",
        "/tmp:rw,nosuid,nodev",
        "--tmpfs",
        "/work:ro,nosuid,nodev",
        "--tmpfs",
        "/home/node/.codex:rw,nosuid,nodev,uid=1000,gid=1000,mode=0700",
        "--tmpfs",
        "/home/node/.codex/skills:rw,nosuid,nodev,uid=1000,gid=1000,mode=0700",
        "--workdir",
        "/work",
        "--mount",
        f"type=bind,source={cli_cache},target=/home/node/.codex/auth.json,readonly",
        "--mount",
        f"type=bind,source={skill},target=/home/node/.codex/skills/{skill.name},readonly",
        "-e",
        "MC_COORDINATOR_BEARER",
        IMAGE,
        "exec",
        "--json",
        "--ephemeral",
        "--ignore-user-config",
        "--ignore-rules",
        "--skip-git-repo-check",
        "--sandbox",
        "read-only",
        "--model",
        MODEL,
        "-c",
        'web_search="disabled"',
        "-c",
        'approval_policy="never"',
        "-c",
        f'mcp_servers.mission_control.url="http://host.docker.internal:{relay_port}/mcp"',
        "-c",
        'mcp_servers.mission_control.bearer_token_env_var="MC_COORDINATOR_BEARER"',
        "-c",
        "mcp_servers.mission_control.required=true",
    ]
    for feature in DISABLE:
        cmd.extend(["--disable", feature])
    cmd.extend(["-c", "mcp_servers.mission_control.enabled_tools=" + json.dumps(sorted(names))])
    for operation in sorted(names):
        cmd.extend(["-c", f'mcp_servers.mission_control.tools.{operation}.approval_mode="approve"'])
    cmd.append("-")
    write_json(
        out / "spawn.json",
        {
            "model": MODEL,
            "container": name,
            "image": IMAGE,
            "workspace": "/work",
            "ephemeral": True,
            "brief": brief,
            "surface": surface,
            "two_stage": two_stage,
            "disabled": DISABLE,
            "skill": {
                str(p.relative_to(skill)): hashlib.sha256(p.read_bytes()).hexdigest() for p in files
            },
            "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
        },
    )
    env = dict(os.environ, MC_COORDINATOR_BEARER=token)
    with (
        observer,
        (out / "events.jsonl").open("wb") as events,
        (out / "client.log").open("wb") as log,
    ):
        serving = threading.Thread(target=observer.serve_forever, daemon=True)
        serving.start()
        try:
            result = subprocess.run(
                cmd,
                input=prompt.encode(),
                stdout=events,
                stderr=log,
                env=env,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            subprocess.run(["docker", "rm", "--force", name], check=False)
            raise
        finally:
            observer.shutdown()
            serving.join()
    if result.returncode:
        return result.returncode
    if surface == "cli":
        write_json(out / "checked.json", verify_cli(out / "missionctl.jsonl"))
    else:
        write_json(out / "submission.json", verify(out / "coordinator-mcp.jsonl"))
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    verify_cmd = sub.add_parser("verify", help="Verify an existing caller MCP trace offline")
    verify_cmd.add_argument("trace", type=Path)
    comparison = sub.add_parser("compare", help="Compare two independent caller traces offline")
    comparison.add_argument("mcp", type=Path)
    comparison.add_argument("cli", type=Path)
    run = sub.add_parser("run", help="Launch one fresh caller on the configured Codex account")
    run.add_argument(
        "--two-stage",
        action="store_true",
        help="Exercise the skill’s two-stage discovery comparison procedure",
    )
    run.add_argument("--surface", choices=("cli", "mcp"), default="mcp")
    run.add_argument(
        "--missionctl",
        type=Path,
        default=Path(sys.executable).with_name(
            "missionctl.exe" if os.name == "nt" else "missionctl"
        ),
    )
    run.add_argument("--profile", required=True, type=Path)
    run.add_argument("--out", required=True, type=Path)
    run.add_argument("--brief-file", required=True, type=Path)
    run.add_argument("--codex-auth", type=Path, default=Path.home() / ".codex/auth.json")
    run.add_argument("--timeout-seconds", type=int, default=1200)
    args = parser.parse_args()
    if args.action == "compare":
        print(json.dumps(compare(args.mcp, args.cli, verify(args.mcp)), indent=2))
    elif args.action == "verify":
        print(json.dumps(verify(args.trace), indent=2))
    else:
        if args.timeout_seconds <= 0:
            parser.error("--timeout-seconds must be positive")
        root = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory(prefix="mc-caller-skill-") as directory:
            subprocess.run(
                [
                    sys.executable,
                    str(root / "tools/dev/coordinator_skill.py"),
                    "--runtime",
                    str(root),
                    "--require-discovery",
                    "--check",
                    "--install",
                    directory,
                ],
                cwd=root,
                check=True,
            )
            skill = Path(directory) / "skills/mission-control-coordinator"
            raise SystemExit(
                launch(
                    skill,
                    args.profile,
                    args.out,
                    args.brief_file.read_text(encoding="utf-8"),
                    args.codex_auth.resolve(),
                    args.timeout_seconds,
                    args.surface,
                    args.missionctl.resolve(),
                    args.two_stage or args.surface == "cli",
                )
            )
