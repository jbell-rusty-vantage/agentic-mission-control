"""The second pass after a commit: one headless Claude session on Sonnet 5.5, on documents only.

Run by Claude Code's `PostToolUse` hook after a `git commit` that succeeded, in a building
session or in a sub-agent of one. It acts only when the first pass (`commit_owed.py`, no
model) wrote that the commit leaves something owed. Then it starts a headless session with
hooks off, a spend limit and a short list of allowed tools. That session edits documents
only, never code and never a test, commits nothing, and reports. The report reaches the
building session on its next turn, and is kept in the owed queue (owner decisions FV-D183,
FV-D186).

It never blocks and never fails a session: every error is logged to the queue and the exit
status is 0.

    second_pass.py                  # the hook: reads Claude Code's JSON on stdin
    second_pass.py --notes          # print reports not yet shown, start no model
    second_pass.py --drain          # run every pending item now, by hand
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

# The first pass is the file beside this one. Both run as plain scripts, before any install.
sys.path.insert(0, str(Path(__file__).resolve().parent))
commit_owed = importlib.import_module("commit_owed")

CHILD_FLAG = "DEV_SECOND_PASS_CHILD"
MODEL = "claude-sonnet-5-5"
SPEND_LIMIT_USD = "0.50"
SESSION_SECONDS = 900
# A runner cannot hold an item longer than its session may last. Past that its lock is dead.
STALE_LOCK_SECONDS = SESSION_SECONDS + 120
FRESH_COMMIT_SECONDS = 600
CONTEXT_LIMIT = 9000  # Claude Code caps a hook's context at 10,000 characters

GIT_COMMIT = re.compile(r"(^|[;&|(]\s*|\s)git(\s+-[^\s]+(\s+[^\s-][^\s]*)?)*\s+commit\b")
DOCUMENT_PATHS = re.compile(r"(^docs/|(^|/)AGENTS\.md$|^README\.md$|^GLOSSARY\.md$)")
ALLOWED_TOOLS = [
    "Read",
    "Grep",
    "Glob",
    "Edit(docs/**)",
    "Edit(**/AGENTS.md)",
    "Edit(AGENTS.md)",
    "Edit(README.md)",
    "Edit(GLOSSARY.md)",
    "Bash(git show *)",
    "Bash(git diff *)",
    "Bash(git log *)",
    "Bash(python docs/tools/agents_docs_index.py)",
]


def log(queue: Path, text: str) -> None:
    try:
        queue.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with (queue / "second_pass.log").open("a", encoding="utf-8") as handle:
            handle.write(f"{stamp} {text}\n")
    except OSError:
        pass


def read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def write_json(path: Path, data: dict) -> None:
    partial = path.with_suffix(path.suffix + ".partial")
    partial.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n")
    partial.replace(path)


def dirty(repo: Path) -> dict[str, tuple[int, int]]:
    """Every path Git sees as changed or untracked, with its time and size."""
    out = commit_owed.git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    found: dict[str, tuple[int, int]] = {}
    entries = out.split("\0")
    index = 0
    while index < len(entries):
        entry = entries[index]
        index += 1
        if len(entry) < 4:
            continue
        path = entry[3:]
        if entry[0] in "RC":  # a rename or copy is followed by its source path
            index += 1
        try:
            stat = (repo / path).stat()
            found[path] = (stat.st_mtime_ns, stat.st_size)
        except OSError:
            found[path] = (0, 0)
    return found


def claim(item: Path) -> Path | None:
    """One runner for one item: an exclusive lock file, taken over when it is stale."""
    lock = item.with_suffix(".lock")
    try:
        if lock.exists() and time.time() - lock.stat().st_mtime > STALE_LOCK_SECONDS:
            lock.unlink()
        handle = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(handle, str(os.getpid()).encode())
        os.close(handle)
    except OSError:
        return None
    return lock


def run_session(repo: Path, owed: dict) -> dict:
    """Start the headless session and return what it did."""
    claude = shutil.which("claude")
    if not claude:
        return {"state": "failed", "error": "claude is not on PATH"}
    prompt = (Path(__file__).with_name("second_pass_prompt.md")).read_text(encoding="utf-8")
    shown = {k: v for k, v in owed.items() if k not in ("state", "repository", "created")}
    prompt += "\n```json\n" + json.dumps(shown, indent=2) + "\n```\n"
    command = [
        claude,
        "-p",
        "--model",
        MODEL,
        "--output-format",
        "json",
        "--no-session-persistence",
        "--strict-mcp-config",
        "--settings",
        json.dumps({"disableAllHooks": True}),
        "--max-budget-usd",
        SPEND_LIMIT_USD,
        "--tools",
        "Read,Grep,Glob,Edit,Bash",
        "--allowedTools",
        *ALLOWED_TOOLS,
    ]
    env = {**os.environ, CHILD_FLAG: "1"}  # the session we start must not start another
    before = dirty(repo)
    started = time.time()
    try:
        done = subprocess.run(
            command,
            input=prompt,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=repo,
            env=env,
            timeout=SESSION_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"state": "failed", "error": f"no answer in {SESSION_SECONDS} seconds"}
    after = dirty(repo)
    touched = sorted(p for p, stamp in after.items() if before.get(p) != stamp)
    result = {
        "state": "done",
        "model": MODEL,
        "seconds": round(time.time() - started),
        "documents_edited": [p for p in touched if DOCUMENT_PATHS.search(p)],
        "changed_outside_documents": [p for p in touched if not DOCUMENT_PATHS.search(p)],
    }
    try:
        answer = json.loads(done.stdout)
    except json.JSONDecodeError:
        result.update(state="failed", error=(done.stderr or done.stdout)[-400:].strip())
        return result
    result["report"] = str(answer.get("result", "")).strip()
    result["cost_usd"] = answer.get("total_cost_usd")
    result["turns"] = answer.get("num_turns")
    if answer.get("is_error") or done.returncode != 0:
        result.update(state="failed", error=str(answer.get("subtype") or done.stderr[-300:]))
    return result


def process(repo: Path, queue: Path, item: Path) -> None:
    owed = read_json(item)
    if owed.get("state") != "pending":
        return
    lock = claim(item)
    if lock is None:
        return
    try:
        result = run_session(repo, owed)
        owed.update(result, shown=False)
        write_json(item, owed)
        log(queue, f"{item.stem}: {owed['state']}, cost {owed.get('cost_usd')}")
    finally:
        lock.unlink(missing_ok=True)


def notes(queue: Path, mark_shown: bool) -> str:
    """The reports not yet shown to a building session, oldest first."""
    parts: list[str] = []
    for item in sorted(queue.glob("*.json"), key=lambda p: p.stat().st_mtime):
        owed = read_json(item)
        if owed.get("state") not in ("done", "failed") or owed.get("shown"):
            continue
        sha = str(owed.get("commit", ""))[:12]
        head = f"Second pass ({owed.get('model', MODEL)}) after commit {sha}"
        head += f' "{str(owed.get("subject", ""))[:70]}"'
        if owed.get("state") == "failed":
            parts.append(f"{head}: it did not finish ({owed.get('error', 'no reason given')}).")
        else:
            cost = owed.get("cost_usd")
            spent = f"{cost:.2f} dollars" if isinstance(cost, (int, float)) else "an unknown sum"
            lines = [f"{head}, which cost {spent}:"]
            edited = owed.get("documents_edited") or []
            if edited:
                lines.append(
                    "It edited these documents in your working tree and committed nothing. "
                    "Read the diff and commit them with your next commit: " + ", ".join(edited)
                )
            outside = owed.get("changed_outside_documents") or []
            if outside:
                lines.append(
                    "These paths outside the documents changed while it ran. If they are not "
                    "your own edits, look at them: " + ", ".join(outside)
                )
            lines.append(str(owed.get("report", "")))
            parts.append("\n".join(lines))
        if mark_shown:
            owed["shown"] = True
            write_json(item, owed)
    waiting = sum(1 for i in queue.glob("*.json") if read_json(i).get("state") == "pending")
    if waiting:
        parts.append(f"{waiting} commit(s) still wait for their second pass.")
    return "\n\n".join(parts)[:CONTEXT_LIMIT]


def emit(event: str, text: str) -> None:
    if text:
        output = {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}
        sys.stdout.write(json.dumps(output) + "\n")


def pending(queue: Path) -> bool:
    return any(read_json(item).get("state") == "pending" for item in queue.glob("*.json"))


def start_runner(repo: Path) -> None:
    """Start `--drain` as a process of its own, so that it outlives the session that committed.

    Claude Code ends a hook's process when its session ends, and a session often ends right
    after its last commit. The runner is therefore started detached, by a launcher that exits
    at once, so that nothing still alive is its parent.
    """
    command = [sys.executable, "-X", "utf8", str(Path(__file__).resolve()), "--drain"]

    def start(flags: int, new_session: bool) -> None:
        subprocess.Popen(
            command,
            cwd=repo,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=flags,
            start_new_session=new_session,
        )

    if os.name != "nt":
        start(0, new_session=True)
        return
    flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        start(flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, new_session=False)
    except OSError:  # the job this process is in does not let a child leave it
        start(flags, new_session=False)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--notes", action="store_true")
    parser.add_argument("--drain", action="store_true")
    parser.add_argument("--launch", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if os.environ.get(CHILD_FLAG) or (os.environ.get("DEV_SECOND_PASS", "").lower() == "off"):
        return 0
    try:
        raw = "" if sys.stdin is None or sys.stdin.isatty() else sys.stdin.read()
        hook = json.loads(raw) if raw.strip() else {}
    except (OSError, json.JSONDecodeError):
        hook = {}
    event = str(hook.get("hook_event_name") or "PostToolUse")
    start = Path(os.environ.get("CLAUDE_PROJECT_DIR") or hook.get("cwd") or Path.cwd())
    repo = commit_owed.repo_root(start)
    if repo is None:
        return 0
    try:
        queue = commit_owed.queue_dir(repo)
    except commit_owed.LedgerError as error:  # a hook never fails the tool call
        sys.stderr.write(f"second_pass: {error}\n")
        return 0
    try:
        in_sub_agent = bool(hook.get("agent_id"))
        if args.notes:
            emit(event, notes(queue, mark_shown=not in_sub_agent))
            return 0
        if args.launch:
            start_runner(repo)
            return 0
        if args.drain:
            if queue.is_dir():
                for item in sorted(queue.glob("*.json"), key=lambda p: p.stat().st_mtime):
                    process(repo, queue, item)
            return 0
        command = str((hook.get("tool_input") or {}).get("command", ""))
        if hook.get("tool_name") != "Bash" or not GIT_COMMIT.search(command):
            return 0
        if "--dry-run" in command:
            return 0
        # Where Git's own hook is not installed, do its work for the commit just made.
        stamp = commit_owed.git(repo, "show", "-s", "--format=%ct", "HEAD").strip()
        head = commit_owed.git(repo, "rev-parse", "HEAD").strip()
        fresh = stamp.isdigit() and time.time() - int(stamp) < FRESH_COMMIT_SECONDS
        if head and fresh and not commit_owed.owed_file(repo, head).exists():
            found = commit_owed.classify(repo, head)
            if found is not None:
                commit_owed.write_owed(repo, found)
        if not queue.is_dir() or not pending(queue):
            emit(event, notes(queue, mark_shown=not in_sub_agent))
            return 0
        launcher = [sys.executable, "-X", "utf8", str(Path(__file__).resolve()), "--launch"]
        subprocess.run(launcher, cwd=repo, timeout=60, check=False)
        # Wait for the runner, so that its report reaches this session on its next turn. If the
        # session ends first, this process ends with it and the runner goes on alone: the report
        # is then shown at the next commit, the next sub-agent's return, or the next session.
        deadline = time.time() + SESSION_SECONDS + 60
        while pending(queue) and time.time() < deadline:
            time.sleep(3)
        # A sub-agent sees the report and leaves it for the session that started it.
        emit(event, notes(queue, mark_shown=not in_sub_agent))
    except Exception as error:  # a hook must never fail a session
        log(queue, f"error: {type(error).__name__}: {error}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
