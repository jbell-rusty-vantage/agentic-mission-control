"""The second pass after a commit: Sonnet 5.5 in Claude Code or GPT-6.2 Sol in Codex.

Run from the coding harness after a commit. It acts only when
the first pass (commit_owed.py) wrote that the commit leaves something owed. Then it starts
a headless session with hooks off and a time limit. That session edits documents
only, never code and never a test, commits nothing, and reports. The report reaches the
building session on its next turn, and is kept in the owed queue (owner decisions FV-D183,
FV-D186).

It never blocks and never fails a session: every error is logged to the queue and the exit
status is 0.

    second_pass.py                  # the hook: reads Claude Code's JSON on stdin
    second_pass.py --notes          # print reports not yet shown, start no model
    second_pass.py --drain --backend codex  # run the pending items with GPT-6.2 Sol
"""

from __future__ import annotations

import argparse
import hashlib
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
codex_review = importlib.import_module("codex_second_pass")
review_prompt = importlib.import_module("review_prompt")

CHILD_FLAG = "DEV_SECOND_PASS_CHILD"
MODEL = "claude-sonnet-5-5"
CODEX_MODEL = "gpt-6.2-sol"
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
    "Bash(./dev --help)",
    "Bash(./dev search *)",
    "Bash(./dev why *)",
    "Bash(./dev context MCB-*)",
    "Bash(missionctl --help)",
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


def run_session(repo: Path, owed: dict, backend: str) -> dict:
    """Start the headless session and return what it did."""
    model = CODEX_MODEL if backend == "codex" else MODEL
    cli = shutil.which(backend)
    if not cli:
        return {"state": "failed", "model": model, "error": f"{backend} is not on PATH"}
    prompt = review_prompt.review_context()
    prompt += "\n" + Path(__file__).with_name("second_pass_prompt.md").read_text(encoding="utf-8")
    shown = {
        k: v for k, v in owed.items() if k not in ("state", "repository", "created", "dispatch")
    }
    prompt += "\n```json\n" + json.dumps(shown, indent=2) + "\n```\n"
    originals = {}
    if backend == "codex":
        originals = codex_review.documents(repo, owed)
        prompt += codex_review.instructions(repo, owed, originals)
    command = (
        [
            cli,
            "-a",
            "never",
            "exec",
            "--ephemeral",
            "--ignore-user-config",
            "--disable",
            "hooks",
            "--sandbox",
            "read-only",
            "--model",
            CODEX_MODEL,
            "--output-schema",
            str(Path(__file__).with_name("codex_second_pass.schema.json")),
            "-",
        ]
        if backend == "codex"
        else [
            cli,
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
    )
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
        message = f"no answer in {SESSION_SECONDS} seconds"
        return {"state": "failed", "model": model, "error": message}
    except OSError as error:
        return {"state": "failed", "model": model, "error": str(error)}
    if backend == "codex" and done.returncode == 0:
        answer = json.loads(done.stdout)
        codex_review.apply_edits(repo, originals, answer["edits"])
    regeneration_error = ""
    if done.returncode == 0 and owed.get("regenerate"):
        try:
            codex_review.regenerate(repo, owed["regenerate"])
        except Exception as error:
            regeneration_error = f"\nCOULD NOT\n- Regenerate documents: {error}"
    after = dirty(repo)
    touched = sorted(p for p, stamp in after.items() if before.get(p) != stamp)
    result = {
        "state": "done",
        "model": model,
        "seconds": round(time.time() - started),
        "documents_edited": [p for p in touched if DOCUMENT_PATHS.search(p)],
        "changed_outside_documents": [p for p in touched if not DOCUMENT_PATHS.search(p)],
    }
    if backend == "codex":
        if done.returncode or not done.stdout.strip():
            result.update(state="failed", error=done.stderr[-400:].strip() or "empty report")
        else:
            result["report"] = answer["report"] + regeneration_error
        return result
    try:
        answer = json.loads(done.stdout)
    except json.JSONDecodeError:
        result.update(state="failed", error=(done.stderr or done.stdout)[-400:].strip())
        return result
    result["report"] = str(answer.get("result", "")).strip() + regeneration_error
    result["cost_usd"] = answer.get("total_cost_usd")
    result["turns"] = answer.get("num_turns")
    if answer.get("is_error") or done.returncode != 0:
        result.update(state="failed", error=str(answer.get("subtype") or done.stderr[-300:]))
    return result


def process(repo: Path, queue: Path, item: Path, backend: str) -> None:
    owed = read_json(item)
    if owed.get("state") != "pending":
        return
    lock = claim(item)
    if lock is None:
        return
    try:
        owed = read_json(item)
        if owed.get("state") != "pending" or Path(owed["repository"]) != repo:
            return
        try:
            result = run_session(repo, owed, backend)
        except Exception as error:
            result = {
                "state": "failed",
                "model": CODEX_MODEL if backend == "codex" else MODEL,
                "error": str(error),
            }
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
        if parts and sum(map(len, parts)) >= CONTEXT_LIMIT:
            break
        if mark_shown:
            delivery_lock = claim(item.with_suffix(".delivery.json"))
            if delivery_lock is None:
                continue
            try:
                owed = read_json(item)
                if owed.get("shown"):
                    continue
                owed["shown"] = True
                write_json(item, owed)
            finally:
                delivery_lock.unlink(missing_ok=True)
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
    waiting = sum(1 for i in queue.glob("*.json") if read_json(i).get("state") == "pending")
    if waiting:
        parts.append(f"{waiting} commit(s) still wait for their second pass.")
    return "\n\n".join(parts)[:CONTEXT_LIMIT]


def emit(event: str, text: str) -> None:
    if text:
        output = {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}
        sys.stdout.write(json.dumps(output) + "\n")


def pending_items(queue: Path, repo: Path, session: str | None = None) -> list[Path]:
    """None selects all for a manual drain. An empty session selects unassigned commits."""
    items = []
    for item in sorted(queue.glob("*.json"), key=lambda p: p.stat().st_mtime):
        owed = read_json(item)
        if owed.get("state") != "pending" or Path(owed.get("repository", "")) != repo:
            continue
        owner = (owed.get("dispatch") or {}).get("session", "")
        if session is None or session == owner:
            items.append(item)
    return items


def codex_commit_fallback(repo: Path, queue: Path, hook: dict, before: bool) -> None:
    """Find successful commits even when the shell suppresses installed Git hooks."""
    tool = hook.get("tool_input") or {}
    if not GIT_COMMIT.search(str(tool.get("command") or tool.get("cmd") or "")):
        return
    session, call = hook.get("session_id"), hook.get("tool_use_id")
    if not session or not call:
        return
    key = hashlib.sha256(f"{session}/{call}".encode()).hexdigest()
    marker = queue / "calls" / key
    if before:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(commit_owed.git(repo, "rev-parse", "--verify", "HEAD").strip())
        return
    if not marker.exists():
        return
    previous = marker.read_text()
    marker.unlink(missing_ok=True)
    if previous == commit_owed.git(repo, "rev-parse", "--verify", "HEAD").strip():
        return
    commits = []
    for line in commit_owed.git(repo, "reflog", "show", "--format=%H%x09%gs", "HEAD").splitlines():
        sha, _, action = line.partition("\t")
        if sha == previous:
            break
        if action.startswith(("commit:", "commit (")):
            commits.append(sha)
    else:
        if previous:  # the previous checkout disappeared from the reflog
            return
    dispatch = {"session": session, "backend": os.environ.get("DEV_SECOND_PASS_BACKEND") or "codex"}
    for sha in reversed(commits):
        item = commit_owed.owed_file(repo, sha)
        if item.exists():
            lock = claim(item)
            if lock is None:
                continue
            try:
                record = read_json(item)
                if record.get("state") == "pending" and not record.get("dispatch"):
                    write_json(item, {**record, "dispatch": dispatch})
            finally:
                lock.unlink(missing_ok=True)
            continue
        owed = commit_owed.classify(repo, sha)
        if owed is not None:
            commit_owed.write_owed(repo, owed, dispatch=dispatch)


def start_runner(repo: Path, backend: str, commit: str | None = None, session: str = "") -> None:
    """Start `--drain` as a process of its own, so that it outlives the session that committed.

    Claude Code ends a hook's process when its session ends, and a session often ends right
    after its last commit. The runner is therefore started detached, by a launcher that exits
    at once, so that nothing still alive is its parent.
    """
    if backend not in ("codex", "claude"):
        raise ValueError(f"unknown second-pass backend: {backend}")
    command = [sys.executable, "-X", "utf8", str(Path(__file__).resolve()), "--backend", backend]
    command.extend(["--commit", commit] if commit else ["--drain", "--session", session])
    env = os.environ.copy()
    for key in commit_owed.git(repo, "rev-parse", "--local-env-vars").splitlines():
        env.pop(key, None)

    def start(flags: int, new_session: bool) -> None:
        subprocess.Popen(
            command,
            cwd=repo,
            env=env,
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
    parser.add_argument("--after-codex-shell", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--before-codex-shell", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--drain", action="store_true")
    parser.add_argument("--commit", help="process a single queued commit")
    parser.add_argument("--session", help=argparse.SUPPRESS)
    parser.add_argument("--backend", choices=["claude", "codex"])
    parser.add_argument("--launch", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    backend = args.backend or os.environ.get("DEV_SECOND_PASS_BACKEND") or "claude"
    if os.environ.get(CHILD_FLAG) or (os.environ.get("DEV_SECOND_PASS", "").lower() == "off"):
        return 0
    try:
        raw = "" if sys.stdin is None or sys.stdin.isatty() else sys.stdin.read()
        hook = json.loads(raw) if raw.strip() else {}
    except (OSError, json.JSONDecodeError):
        hook = {}
    event = str(hook.get("hook_event_name") or "PostToolUse")
    start = Path(hook.get("cwd") or (hook and os.environ.get("CLAUDE_PROJECT_DIR")) or Path.cwd())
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
        if args.before_codex_shell or args.after_codex_shell:
            codex_commit_fallback(repo, queue, hook, args.before_codex_shell)
        if args.before_codex_shell:
            return 0
        if args.after_codex_shell:
            session = hook.get("session_id")
            items = pending_items(queue, repo, session) if session else []
            if items:
                start_runner(repo, "codex", session=session)
                deadline = time.monotonic() + SESSION_SECONDS + 10
                while time.monotonic() < deadline and any(
                    read_json(item).get("state") == "pending" for item in items
                ):
                    time.sleep(2)
                emit(event, notes(queue, mark_shown=not in_sub_agent))
            return 0
        if args.notes:
            emit(event, notes(queue, mark_shown=not in_sub_agent))
            return 0
        if backend not in ("claude", "codex"):
            raise ValueError(f"unknown second-pass backend: {backend}")
        if args.commit:
            if re.fullmatch("[0-9a-f]{40}|[0-9a-f]{64}", args.commit):
                process(repo, queue, commit_owed.owed_file(repo, args.commit), backend)
            return 0
        if args.launch:
            start_runner(repo, backend)
            return 0
        if args.drain:
            for item in pending_items(queue, repo, args.session):
                selected = backend
                if args.session:
                    selected = read_json(item)["dispatch"]["backend"]
                if selected not in ("claude", "codex"):
                    raise ValueError(f"unknown second-pass backend: {selected}")
                process(repo, queue, item, selected)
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
        if not pending_items(queue, repo, ""):
            emit(event, notes(queue, mark_shown=not in_sub_agent))
            return 0
        launcher = [
            sys.executable,
            "-X",
            "utf8",
            str(Path(__file__).resolve()),
            "--launch",
            "--backend",
            backend,
        ]
        subprocess.run(launcher, cwd=repo, timeout=60, check=False)
        # Wait for the runner, so that its report reaches this session on its next turn. If the
        # session ends first, this process ends with it and the runner goes on alone: the report
        # is then shown at the next commit, the next sub-agent's return, or the next session.
        deadline = time.time() + SESSION_SECONDS + 60
        while pending_items(queue, repo, "") and time.time() < deadline:
            time.sleep(3)
        # A sub-agent sees the report and leaves it for the session that started it.
        emit(event, notes(queue, mark_shown=not in_sub_agent))
    except Exception as error:  # a hook must never fail a session
        log(queue, f"error: {type(error).__name__}: {error}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
