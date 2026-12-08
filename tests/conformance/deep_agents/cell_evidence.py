"""Record the pinned graph at its stream and model boundaries and compare later durable entries."""

import json
import re
from contextlib import contextmanager
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from unittest.mock import patch

from langgraph.graph.state import CompiledStateGraph
from pydantic_core import to_jsonable_python

from mission_control.adapters.providers.deep_agents.scripted_model import ScriptedChatModel
from mission_control.domain.engine.canonical_json import encode_value, hash_bytes, hash_canonical

SUITES = Path(__file__).resolve().parent
ROOT = SUITES.parents[2]
EVIDENCE = ROOT / "src/mission_control/domain/search/table_data/evidence/deep_agents"
UUID_TEXT = re.compile(r"(?i)[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")


class SessionRecording:
    def __init__(self):
        self.parts = []
        self.requests = []
        self.replies = []

    @contextmanager
    def observe(self):
        stream = CompiledStateGraph.astream
        model_stream = ScriptedChatModel._astream

        async def parts(graph, *args, **kwargs):
            async for part in stream(graph, *args, **kwargs):
                self.parts.append(to_jsonable_python(part))
                yield part

        async def model(scripted, messages, *args, **kwargs):
            self.requests.append(to_jsonable_python(messages))
            reply = {"chunks": []}
            self.replies.append(reply)
            try:
                async for chunk in model_stream(scripted, messages, *args, **kwargs):
                    reply["chunks"].append(to_jsonable_python(chunk.message))
                    yield chunk
            except Exception as exc:
                reply["fault"] = type(exc).__name__
                raise

        with (
            patch.object(CompiledStateGraph, "astream", parts),
            patch.object(ScriptedChatModel, "_astream", model),
        ):
            yield

    def document(self, rows):
        assert self.parts and self.requests and self.replies and rows
        return {
            "pin": version("deepagents"),
            "stream_parts": self.parts,
            "model_requests": self.requests,
            "model_replies": self.replies,
            "entries": comparable_entries(rows),
        }


def comparable_entries(rows):
    """Keep the complete ordered entry payload, normalizing generated identities and clocks."""
    identities = {}
    threads = {row.facts["handle"]["thread_id"] for row in rows if row.kind == "point"}

    def stable(value):
        if isinstance(value, str):
            for thread in threads:
                value = value.replace(thread, "<thread>")
            return UUID_TEXT.sub(
                lambda match: identities.setdefault(match[0], f"<id-{len(identities)}>"), value
            )
        if isinstance(value, dict):
            return {key: stable(v) for key, v in value.items()}
        if isinstance(value, list):
            return [stable(v) for v in value]
        return value

    entries = []
    for row in rows:
        entry = encode_value(row)
        for key in ("time", "position", "recorded_at"):
            del entry[key]
        facts = entry["facts"]
        if "duration_ms" in facts:
            assert isinstance(facts["duration_ms"], int) and facts["duration_ms"] >= 0
            facts["duration_ms"] = "<elapsed>"
        for field in ("key", "cause", "after_point"):
            entry[field] = stable(entry[field])
        for field in ("handle", "history_last", "message_id"):
            if field in facts:
                facts[field] = stable(facts[field])
        entries.append(entry)
    return entries


def write_document(path, document):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def verify_cell(cell, cases, recording, *, record=False, observations=None):
    """Publish only after the caller has exercised every case and checked its assertions."""
    suite = SUITES / cell
    verify_recording(suite, recording, record=record)
    verify_report(
        suite,
        cell,
        cases,
        recording["pin"],
        EVIDENCE / f"{cell}.json",
        record=record,
        observations=observations,
    )


def verify_recording(suite, recording, *, record=False):
    session = suite / "session.json"
    assert recording["pin"] == version("deepagents")
    if not record:
        expected = json.loads(session.read_bytes())
        assert expected["pin"] == recording["pin"] and expected["stream_parts"]
        assert expected["model_requests"] and expected["model_replies"]
        if suite.name == "open_reference":
            from tests.conformance.deep_agents.open_reference.recording import scoped_entries

            assert scoped_entries(expected["entries"]) == scoped_entries(recording["entries"]), (
                suite.name
            )
        else:
            assert expected["entries"] == recording["entries"], suite.name
        assert expected.get("recovery") == recording.get("recovery"), suite.name
    else:
        write_document(session, recording)


def verify_report(suite, cell, cases, pin, report, *, record=False, observations=None):
    case_inputs = [
        {"name": name, "input_hash": hash_canonical(inputs), "outcome": "passed"}
        for name, inputs in cases.items()
    ]
    evidence = {
        "case_set": suite.relative_to(ROOT).as_posix(),
        "provider": "provider:deep_agents",
        "pin": pin,
        "cell": cell,
        "outcome": "passed",
        "cases": case_inputs,
    }
    if observations is not None:
        evidence["observations"] = observations
    result = {**evidence, "ran_at": datetime.now(UTC).isoformat()}
    if record:
        write_document(report, result)
    else:
        published = json.loads(report.read_bytes())
        assert datetime.fromisoformat(published.pop("ran_at")).tzinfo is not None
        assert published == evidence, cell
    return result


def case_source(name):
    return hash_bytes((SUITES / name).read_bytes().replace(b"\r\n", b"\n"))
