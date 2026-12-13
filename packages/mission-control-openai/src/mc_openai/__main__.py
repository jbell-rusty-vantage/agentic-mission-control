"""Operator entry point for discovery, dry runs, provider calls and receipt lookup."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from contextlib import ExitStack, closing
from pathlib import Path

import openai
from dotenv import dotenv_values

from . import Payload
from .catalog import Refused, discover
from .inputs import Bindings
from .provider import execute
from .session import Journal, Turn


def _print(value: Payload) -> None:
    print(json.dumps(value, ensure_ascii=True, allow_nan=False), flush=True)


def _parse() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="missionctl openai",
        description="Operator-local OpenAI SDK. Uses project credits only with run --send.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    lookup = commands.add_parser("discover", help="list calls or print one SDK input schema")
    lookup.add_argument("call", nargs="?")
    lookup.add_argument("--field", help="one field or tool, such as tools.mcp")
    run = commands.add_parser("run", help="validate one JSON turn, optionally send it")
    run.add_argument("file", help="JSON file or - for UTF-8 stdin")
    run.add_argument(
        "--variables", help="override typed variables with a JSON object from file or -"
    )
    run.add_argument("--step", help="use a fresh step name with a saved turn")
    run.add_argument("--send", action="store_true", help="authorize this provider action")
    history = commands.add_parser("history", help="inspect receipts under the current key")
    history.add_argument("session")
    for command in (run, history):
        command.add_argument("--env-file", type=Path, help="explicit operator credential file")
        command.add_argument(
            "--journal", type=Path, default=Path.home() / ".missionctl" / "openai.sqlite3"
        )
    return parser.parse_args()


def _document(path: str) -> Payload:
    data = sys.stdin.buffer.read() if path == "-" else Path(path).read_bytes()
    value = json.loads(data.decode("utf-8-sig"))
    if not isinstance(value, dict):
        raise Refused("Expected a JSON object.")
    return value


def _turn(options: argparse.Namespace) -> Turn:
    if options.file == options.variables == "-":
        raise Refused("Choose one document for stdin.")
    document = _document(options.file)
    if options.step is not None:
        document["step"] = options.step
    turn = Turn.model_validate(document)
    if options.variables:
        turn.variables.update(_document(options.variables))
    return turn


def _run(options: argparse.Namespace) -> Payload:
    if options.command == "discover":
        return discover(options.call, options.field)
    environment = dict(os.environ)
    if options.env_file:
        with options.env_file.open(encoding="utf-8-sig") as stream:
            values = dotenv_values(stream=stream, interpolate=False)
            environment.update({key: val for key, val in values.items() if val})
    key = environment.get("OPENAI_API_KEY")
    sending = options.command == "run" and options.send
    if not key and (sending or options.command == "history"):
        raise Refused("OPENAI_API_KEY required. Supply the operator environment or --env-file.")
    with ExitStack() as stack:
        if sending:
            options.journal.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = options.journal if sending or options.journal.exists() else ":memory:"
        connection = stack.enter_context(closing(sqlite3.connect(path)))
        journal = Journal(connection, key or "offline")
        if options.command == "history":
            return journal.history(options.session)
        turn = _turn(options)
        bindings = Bindings(environment, sending)
        client = None
        if sending and key:
            bindings.values.add(key)
            client = stack.enter_context(
                openai.OpenAI(
                    api_key=key,
                    base_url="https://api.openai.com/v1",
                    max_retries=0,
                    http_client=openai.DefaultHttpxClient(
                        trust_env=False, follow_redirects=False, timeout=600
                    ),
                )
            )
        return execute(turn, journal, bindings, client, lambda event: _print({"event": event}))


def main() -> int:
    """Report refusals without printing SDK tracebacks, credentials or request payloads."""
    options = _parse()
    try:
        reply = _run(options)
        _print(reply)
        receipt = reply.get("receipt", {}) if options.command == "run" else {}
        if receipt.get("status") in {"failed", "cancelled", "expired", "incomplete"}:
            return 1
        return 0
    except Refused as error:
        _print({"refused": str(error)})
    except Exception as error:
        _print(
            {
                "refused": type(error).__name__,
                "hint": "Check inputs and history before sending another step.",
            }
        )
    return 1


if __name__ == "__main__":
    sys.exit(main())
