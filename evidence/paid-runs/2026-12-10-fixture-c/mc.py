"""Helper: run one Mission Control call (cli or api), save the raw reply, append to call-log.jsonl.

Usage:
  python mc.py cli <operation> "<outcome-placeholder>" -- <missionctl args...>
  python mc.py api <reads|acts> <operation> <body.json>
The outcome line is written later with `python mc.py outcome <n> "<text>"`.
"""
import json
import os
import subprocess
import sys
import urllib.request
import urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, "call-log.jsonl")
RAW = os.path.join(HERE, "raw")
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
PROFILE = "belllabs-local-fixture-c"


def next_n():
    if not os.path.exists(LOG):
        return 1
    with open(LOG, encoding="utf-8") as f:
        return sum(1 for line in f if line.strip()) + 1


def append(entry):
    with open(LOG, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(entry) + "\n")


def save(n, op, text):
    os.makedirs(RAW, exist_ok=True)
    p = os.path.join(RAW, f"{n:02d}-{op}.json")
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return p


def token():
    with open(os.path.expanduser(f"~/.missionctl/{PROFILE}.json"), encoding="utf-8") as f:
        d = json.load(f)
    for k in ("token", "bearer", "access_token", "api_token"):
        if k in d:
            return d[k], d.get("server") or d.get("url")
    raise SystemExit("token field not found; keys: " + ",".join(d.keys()))


def main():
    mode = sys.argv[1]
    if mode == "cli":
        op = sys.argv[2]
        args = sys.argv[3:]
        log_args = json.loads(os.environ.get("MC_LOG_ARGS", "null"))
        if log_args is None:
            log_args = args
        cmd = ["uv", "run", "missionctl", op, *args, "--profile", PROFILE, "--json"]
        env = dict(os.environ, MSYS_NO_PATHCONV="1", PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
        r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
        n = next_n()
        out = r.stdout + (("\n--stderr--\n" + r.stderr) if r.stderr.strip() else "")
        p = save(n, op, out)
        append({"n": n, "surface": "cli", "operation": op, "args": log_args,
                "outcome": f"exit {r.returncode}; raw {os.path.relpath(p, HERE)}"})
        print(f"[n={n} exit={r.returncode}] raw={p}")
        print(out)
    elif mode in ("api", "mcp"):
        kind, op, body_path = sys.argv[2], sys.argv[3], sys.argv[4]
        with open(body_path, encoding="utf-8") as f:
            body = json.load(f)
        tok, _ = token()
        if mode == "api":
            url = f"http://127.0.0.1:8700/v1/{kind}/{op}"
            payload = body
        else:
            url = "http://127.0.0.1:8700/mcp"
            payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": op, "arguments": body}}
        req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST",
                                     headers={"Authorization": f"Bearer {tok}",
                                              "Content-Type": "application/json",
                                              "Accept": "application/json, text/event-stream"})
        try:
            with urllib.request.urlopen(req, timeout=300) as resp:
                status, text = resp.status, resp.read().decode()
        except urllib.error.HTTPError as e:
            status, text = e.code, e.read().decode()
        n = next_n()
        p = save(n, op, text)
        log_args = {k: ("<manifest yaml>" if k == "manifest" else v) for k, v in body.items()}
        append({"n": n, "surface": mode, "operation": op, "args": log_args,
                "outcome": f"HTTP {status}; raw {os.path.relpath(p, HERE)}"})
        print(f"[n={n} HTTP {status}] raw={p}")
        print(text)
    elif mode == "outcome":
        n, text = int(sys.argv[2]), sys.argv[3]
        with open(LOG, encoding="utf-8") as f:
            lines = [json.loads(l) for l in f if l.strip()]
        for e in lines:
            if e["n"] == n:
                e["outcome"] = text + " (" + e["outcome"] + ")"
        with open(LOG, "w", encoding="utf-8", newline="\n") as f:
            for e in lines:
                f.write(json.dumps(e) + "\n")


if __name__ == "__main__":
    main()
