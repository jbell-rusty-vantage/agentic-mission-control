"""A run's readable transcript, from Mission Control's run and record reads (SD-179).

The core of `./dev evidence` (`tools/dev/runs.py`), which gives it `read`, one operation's reply
through the run's `missionctl` profile: `export_transcript(read, run_id, objective, out, receipt)`.
Every paid fixture keeps this transcript beside its receipt (docs/BUILD.md, "Paid fixture
transcripts"); a scripted run gets the same.

The reads are named as the registry names them since 2.1.0 (`run_show`, `run_units`,
`run_entries`, `run_entry`). A paid run's call log written before then (`evidence/paid-runs/**`)
names the retired operations; `read_call_log` reads either, each retired name mapped to its
current one through `tools/quality/retired-operations.toml`.
"""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from collections import Counter
from contextlib import nullcontext
from functools import cache
from pathlib import Path
from tempfile import TemporaryDirectory

BODY_KINDS = {
    "message",
    "tool_call",
    "subagent_call",
    "shell",
    "output_submitted",
    "output_refused",
}
RETIRED = Path(__file__).resolve().parents[2] / "tools" / "quality" / "retired-operations.toml"


@cache
def renamed(table=RETIRED):
    """Each retired operation name and the name that replaced it, read once from `table`."""
    try:
        rows = tomllib.loads(Path(table).read_text(encoding="utf-8"))["renamed"]
    except (OSError, tomllib.TOMLDecodeError, KeyError) as error:
        raise ValueError(
            f"cannot read the retired operation names from {table} ({error}): ./dev docs writes it"
        ) from None
    return {row["old"]: row["new"] for row in rows}


def current_operation(name, table=RETIRED):
    """An operation's current name: a retired name mapped to its replacement, any other as is."""
    return renamed(table).get(name, name)


def read_call_log(path, table=RETIRED):
    """A paid run's call log (JSON lines), each line's `operation` under its current name; a line
    written under a retired name keeps that name in `logged_as`."""
    with Path(path).open(encoding="utf-8") as stream:
        for line in stream:
            if not line.strip():
                continue
            call = json.loads(line)
            name = current_operation(call["operation"], table)
            if name != call["operation"]:
                call = call | {"operation": name, "logged_as": call["operation"]}
            yield call


def pages(read, run_id, operation, collection, **fields):
    after = None
    while True:
        reply = read(operation, {"run_id": run_id, "after": after, **fields})
        if reply.get("run_id", run_id) != run_id:
            raise ValueError(f"{operation} returned another run")
        yield from reply[collection]
        # `run_units` replies with one `page` object; `run_entries`, and every reply written
        # before 2.1.0, with a top-level `next`.
        cursor = reply["page"]["next"] if "page" in reply else reply["next"]
        if cursor is None:
            return
        if after is not None and cursor <= after:
            raise ValueError(f"{operation} cursor stopped advancing")
        after = cursor


def delivery_item(run_id, row, document):
    """Project a verified per-item receipt without vendor, tenant or thread identifiers."""
    if not isinstance(document, dict) or not isinstance(document.get("item"), dict):
        return None  # Older whole-plan records, empty plans and workspace restores.
    who = document.get("recipient")
    if not isinstance(who, dict) or who.get("run") != run_id:
        raise ValueError("Delivery receipt belongs to a different run")
    prefix = f"{who['address']}/attempt:{who['attempt']}/session:{who['session']}"
    if row["address"].rsplit("/entry:", 1)[0] != prefix:
        raise ValueError("Delivery receipt belongs to a different session")
    item = document["item"]
    return {
        "recipient": prefix,
        "position": row["position"],
        "plan": document["plan"],
        "receipt_hash": row["body"]["hash"],
        "binding": item["binding"],
        "source": item["source"],
        "output": item["output"],
        "source_attempt": item.get("source_attempt"),
        "revision_id": item.get("revision_id"),
        "source_hash": item.get("source_hash") or item["hash"],
        "select": item.get("select"),
        "placement": item["placement"],
        "delivered_hash": item["hash"],
        "delivered_bytes": item["size"],
        "contract": item.get("contract"),
        "needs": item.get("needs"),
        **({"sections": item["sections"]} if item.get("sections") else {}),
    }


def body_text(read, run_id, row, *, transfers=None, exported=None):
    """Read once, verify contiguous pages and project the same public body to both formats."""
    body = row["body"]
    if exported is None:
        exported = {}
    exported["state"] = body["state"] if body else "missing"
    if body is None:
        return "_No body recorded._"
    if body["state"] != "present":
        return f"_Body {body['state']}._"
    pieces = []
    offset = 0
    redacted = False
    while True:
        page = read(
            "run_entry",
            {"run_id": run_id, "address": row["address"], "offset": offset, "limit": 32000},
        )
        if page["state"] != "present":
            exported["state"] = page["state"]
            return f"_Body {page['state']}._"
        if (
            page.get("run_id", run_id) != run_id
            or page.get("address", row["address"]) != row["address"]
            or page.get("offset", offset) != offset
            or any(
                page.get(field) != body[field] for field in ("hash", "media_type") if field in body
            )
            or (not page.get("redacted") and "size" in body and page.get("size") != body["size"])
        ):
            raise ValueError("Transcript body differs from the record entry")
        if pieces and redacted != page["redacted"]:
            raise ValueError("Transcript redaction changed between pages")
        if page["text"] is None:
            exported["binary"] = True
            return f"_Binary body • {page['media_type']} • {page['size']} bytes • {page['hash']}._"
        pieces.append(page["text"])
        redacted |= page["redacted"]
        cursor = page["next"]
        if cursor is None:
            break
        if cursor <= offset:
            raise ValueError("Body cursor stopped advancing")
        if cursor != offset + len(page["text"].encode()):
            raise ValueError("Transcript page skipped bytes")
        offset = cursor
    content = "".join(pieces)
    if "size" in page and len(content.encode()) != page["size"]:
        raise ValueError("Transcript body length differs from its delivery")
    if not redacted and "hash" in body:
        digest = "sha256:" + hashlib.sha256(content.encode()).hexdigest()
        if digest != body["hash"]:
            raise ValueError("Transcript body bytes differ from the record")
    exported["redacted"] = redacted
    if row["kind"] == "plan_delivered":
        summary = f"Delivery record · `{body['hash']}` · {body['state']}"
        if redacted:
            return summary + " · redacted"
        projected = delivery_item(run_id, row, json.loads(content))
        if projected is None:
            return summary
        if transfers is not None:
            transfers.append(projected)
        content = json.dumps({k: v for k, v in projected.items() if v is not None})
    exported["text"] = content
    if content == "":
        return "_Empty message body._" if row["kind"] == "message" else "_Empty body._"
    language = ""
    if page["media_type"].partition(";")[0] == "application/json":
        try:
            content = json.dumps(json.loads(content), ensure_ascii=False, indent=2)
            language = "json"
        except ValueError:
            pass  # Preserve the recorded text even if it cannot be pretty-printed.
    fence = "`" * max(3, 1 + max(map(len, re.findall(r"`+", content)), default=0))
    notice = "_The record service redacted this body._\n\n" if redacted else ""
    rendered, count = re.subn(
        r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]",
        lambda match: f"\\u{ord(match[0]):04x}",
        content,
    )
    if count:
        notice += f"_Escaped {count} control character(s) for display._\n\n"
    return f"{notice}{fence}{language}\n{rendered}\n{fence}"


def _code(value: str) -> str:
    """Keep file names and provider identifiers inside one Markdown code span."""
    safe = re.sub(r"[\x00-\x1f\x7f]", lambda match: f"\\u{ord(match[0]):04x}", value)
    if "`" not in safe:
        return f"`{safe}`"
    fence = "`" * (1 + max(map(len, re.findall(r"`+", safe))))
    return f"{fence} {safe} {fence}"


def describe(row):
    kind, facts = row["kind"], row["facts"]
    if kind == "plan_delivered":
        return f"Delivery attested · {facts['items']} inputs"
    if kind == "input_opened":
        revision = facts.get("revision_id") or "workflow input"
        label = f"Opened {facts['placement']} `{facts['binding']}` · {revision} · `{facts['hash']}`"
        if page := facts.get("page"):
            label += f" · offset {page['offset']}, {page['returned']} of {page['size']} bytes"
        return label
    if kind == "addition":
        return f"Intervention received at {facts['boundary']} · `{facts['digest']}`"
    if kind == "message":
        return {"agent": "Agent message", "system": "Runtime message", "person": "Person message"}[
            facts["role"]
        ]
    if kind == "tool_call":
        return f"Tool `{facts['tool']}` · {facts.get('status', row['state'])}"
    if kind == "subagent_call":
        return f"Subagent call · {_code(facts['call_id'])} · {facts.get('status', row['state'])}"
    if kind == "shell":
        return (
            f"Shell · {_code(facts['call_id'])} · exit {facts.get('exit_code')} · "
            f"truncated {facts.get('truncated')}"
        )
    if kind == "skill_loaded":
        return f"Loaded `{facts['skill']}` · {_code(facts['call_id'])}"
    if kind == "artifact":
        return (
            f"Workspace file {_code(facts['path'])} · {facts['size']} bytes · "
            f"`{facts['hash']}` · {facts['status']}"
        )
    if kind in {"output_submitted", "output_refused"}:
        return f"{kind.replace('_', ' ').capitalize()} · `{facts['name']}`"
    if kind == "model_call":
        return (
            f"Model call · {facts['model']} · {facts.get('input_tokens', 'unknown')} input"
            f" ({facts.get('cache_read_tokens', 'unknown')} cached) · "
            f"{facts.get('output_tokens', 'unknown')} output · "
            f"{facts.get('finish_reason', row['state'])}"
        )
    if kind == "session_ended":
        return (
            f"Session ended · {facts.get('settlement')} · "
            f"gaps {facts.get('gap_count')} · owed {json.dumps(facts.get('owed'))}"
        )
    if kind in {"provider_status", "fault"}:
        return f"{kind} · {facts.get('status') or facts.get('kind')} · {facts.get('code') or ''}"
    return kind.replace("_", " ").capitalize()


def _public_entry(run_id, row):
    """Keep public linkage and receipt fields. Private checkpoint handles stay out."""
    body = row.get("body") or {}
    return {
        "run_id": run_id,
        **{
            key: row[key]
            for key in (
                "position",
                "address",
                "kind",
                "state",
                "filled_in",
                "reopened",
                "abandoned_reason",
            )
        },
        "facts": {
            key: value
            for key, value in row["facts"].items()
            if key
            in {
                "role",
                "tool",
                "call_id",
                "skill",
                "status",
                "exit_code",
                "timeout_seconds",
                "truncated",
                "duration_ms",
                "name",
                "model",
                "input_tokens",
                "cache_read_tokens",
                "output_tokens",
                "finish_reason",
                "gap",
                "gap_count",
                "settlement",
                "owed",
                "path",
                "size",
                "hash",
            }
        },
        "body": {key: body[key] for key in ("state", "hash", "media_type", "size") if key in body},
    }


def transcript_lines(
    read,
    run_id,
    objective,
    receipt,
    *,
    overview=None,
    timeline=None,
    transfers=None,
    units=None,
    on_entry=None,
    jsonl=None,
):
    run = overview or read("run_show", {"run_id": run_id})
    if run["run_id"] != run_id or (receipt and receipt["run"]["run_id"] != run_id):
        raise ValueError("Run ID differs from the record or receipt")
    yield "# Run transcript"
    yield objective
    yield f"Run `{run_id}` · workflow `{run['workflow_id']}`"
    yield (
        f"Status **{run['status']}** · result **{run['result'] or 'pending'}** · "
        f"accepted **{json.dumps(run['accepted'])}**"
    )
    if run["ended_at"]:
        yield f"Started {run['started_at']} · ended {run['ended_at']}"
    else:
        yield "_Interim read. The run can produce more entries._"
    if "position" in run:
        yield f"Run position at start of read · {run['position']}"
    if receipt:
        exact = run["ended_at"] and receipt["whole_run_priced_from_record"]
        qualifier = "Reconciled" if exact else "Partial"
        yield (
            f"{qualifier} receipt · {receipt['model']} · "
            f"{len(receipt['closed_model_calls'])} closed calls · USD {receipt['recorded_usd']}"
        )
        usage = receipt.get("recorded_totals", {})
        if "input_tokens" in usage:
            yield (
                f"{usage['input_tokens']:,} input tokens ({usage['cache_read_tokens']:,} cached)"
                f" · {usage['output_tokens']:,} output tokens"
            )
    else:
        yield "_No priced receipt supplied. The entries below show recorded usage._"
    if timeline is not None:
        if timeline.run_id != run_id:
            raise ValueError("Timeline belongs to another run")
        yield from timeline.lines()
    yield "## Stage outcomes"
    for unit in units if units is not None else pages(read, run_id, "run_units", "units"):
        reason = f" ({unit['reason']})" if unit["reason"] else ""
        attempt = f" · attempt {unit['attempt']}" if unit.get("attempt") else ""
        waiting = f" · waiting for {unit['wait_reason']}" if unit.get("wait_reason") else ""
        yield f"- `{unit['address']}` · {unit['status']}{reason}{attempt}{waiting}"
    counts = Counter()
    previous_session = None
    last_position = -1
    for row in pages(read, run_id, "run_entries", "entries", limit=100, budget=32000):
        if row["position"] <= last_position:
            raise ValueError("Transcript positions must advance")
        last_position = row["position"]
        kind = row["kind"]
        if kind == "reasoning" or row.get("data_class") is not None or row.get("terms") is not None:
            raise ValueError("Restricted entry appeared in the public transcript")
        if on_entry is not None:
            on_entry(row)
        counts[kind] += 1
        projected = _public_entry(run_id, row)
        rendered = None
        if kind in BODY_KINDS or kind == "plan_delivered":
            rendered = body_text(read, run_id, row, transfers=transfers, exported=projected["body"])
        if jsonl is not None:
            jsonl.write(json.dumps(projected, ensure_ascii=False) + "\n")
        if kind == "point":
            continue
        session = row["address"].rsplit("/entry:", 1)[0]
        if session != previous_session:
            yield f"## Session `{session}`"
            previous_session = session
        yield f"**{row['position']} · {describe(row)}**\n\n`{row['address']}` · {row['state']}"
        if row["filled_in"] or row["reopened"] or row["abandoned_reason"]:
            yield (
                f"Filled in {row['filled_in']} · reopened {row['reopened']} · "
                f"abandonment {row['abandoned_reason']}"
            )
        if rendered is not None:
            yield rendered
        elif kind == "session_ended" and row["facts"].get("gap"):
            yield f"Missing record entries · {_code(json.dumps(row['facts']['gap']))}"
        elif row.get("body") and kind in {"workspace_snapshot", "memory_opened"}:
            yield f"Record body · `{row['body']['hash']}` · {row['body']['state']}"
    yield "## Record coverage"
    yield (
        f"Read {sum(counts.values())} entries in run order. Checkpoints are counted below. "
        "Message, tool and output sections show the bodies available through the record API."
    )
    yield "\n".join(f"- `{kind}` · {number}" for kind, number in sorted(counts.items()))
    if "position" in run:
        latest = read("run_show", {"run_id": run_id})
        if latest["run_id"] != run_id or latest["position"] < max(run["position"], last_position):
            raise ValueError("Run position moved backwards during transcript read")
        if latest["position"] != run["position"]:
            yield (
                f"Run advanced to position {latest['position']} during this read. "
                "The next refresh will reconcile changes to earlier entries."
            )
        else:
            yield f"Run position unchanged through the read · {latest['position']}"


def export_transcript(
    read,
    run_id,
    objective,
    destination,
    receipt=None,
    *,
    overview=None,
    timeline=None,
    transfers=None,
    units=None,
    on_entry=None,
    jsonl=False,
):
    """Stage Markdown and optional sibling JSONL until all reads and writes succeed."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as folder:
        path = Path(folder) / "transcript.md"
        records = path.with_suffix(".jsonl")
        with (
            path.open("w", encoding="utf-8", newline="\n") as stream,
            records.open("w", encoding="utf-8", newline="\n") if jsonl else nullcontext() as lines,
        ):
            for index, part in enumerate(
                transcript_lines(
                    read,
                    run_id,
                    objective,
                    receipt,
                    overview=overview,
                    timeline=timeline,
                    transfers=transfers,
                    units=units,
                    on_entry=on_entry,
                    jsonl=lines,
                )
            ):
                if index:
                    stream.write("\n")
                stream.write(part + "\n")
        if jsonl:
            records.replace(destination.with_suffix(".jsonl"))
        path.replace(destination)
