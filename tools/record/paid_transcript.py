"""Export a readable paid-fixture transcript from Mission Control's run and record reads."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

import httpx

from mission_control.adapters.local.missionctl_profile import read_profile

BODY_KINDS = {"message", "tool_call", "output_submitted", "output_refused"}


def pages(read, run_id, operation, collection, **fields):
    after = None
    while True:
        reply = read(operation, {"run_id": run_id, "after": after, **fields})
        yield from reply[collection]
        cursor = reply["next"]
        if cursor is None:
            return
        if after is not None and cursor <= after:
            raise ValueError(f"{operation} cursor stopped advancing")
        after = cursor


def body_text(read, run_id, row):
    body = row["body"]
    if body is None:
        return "_No body recorded._"
    if body["state"] != "present":
        return f"_Body {body['state']}._"
    pieces = []
    offset = 0
    redacted = False
    while True:
        page = read(
            "open", {"run_id": run_id, "address": row["address"], "offset": offset, "limit": 32000}
        )
        if page["state"] != "present":
            return f"_Body {page['state']}._"
        if page["text"] is None:
            return f"_Binary body • {page['media_type']} • {page['size']} bytes • {page['hash']}._"
        pieces.append(page["text"])
        redacted |= page["redacted"]
        cursor = page["next"]
        if cursor is None:
            break
        if cursor <= offset:
            raise ValueError("Body cursor stopped advancing")
        offset = cursor
    content = "".join(pieces)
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
    return f"{notice}{fence}{language}\n{content}\n{fence}"


def describe(row):
    kind, facts = row["kind"], row["facts"]
    if kind == "message":
        return {"agent": "Agent message", "system": "Runtime message", "person": "Person message"}[
            facts["role"]
        ]
    if kind == "tool_call":
        return f"Tool `{facts['tool']}` · {facts.get('status', row['state'])}"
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


def transcript_lines(read, run_id, objective, receipt):
    run = read("show_run", {"run_id": run_id})
    if run["run_id"] != run_id or (receipt and receipt["run"]["run_id"] != run_id):
        raise ValueError("Run ID differs from the record or receipt")
    yield "# Paid fixture transcript"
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
    yield "## Stage outcomes"
    for unit in pages(read, run_id, "list_units", "units"):
        reason = f" ({unit['reason']})" if unit["reason"] else ""
        yield f"- `{unit['address']}` · {unit['status']}{reason}"
    counts = Counter()
    previous_session = None
    for row in pages(read, run_id, "list_entries", "entries", limit=100, budget=32000):
        kind = row["kind"]
        counts[kind] += 1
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
        if kind in BODY_KINDS:
            yield body_text(read, run_id, row)
    yield "## Record coverage"
    yield (
        f"Read {sum(counts.values())} entries in run order. Checkpoints are counted below. "
        "Message, tool and output sections show the bodies available through the record API."
    )
    yield "\n".join(f"- `{kind}` · {number}" for kind, number in sorted(counts.items()))


def export_transcript(read, run_id, objective, destination, receipt=None):
    """Replace the prior export only after all reads and writes succeed."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as folder:
        path = Path(folder) / "transcript.md"
        with path.open("w", encoding="utf-8", newline="\n") as stream:
            for index, part in enumerate(transcript_lines(read, run_id, objective, receipt)):
                if index:
                    stream.write("\n")
                stream.write(part + "\n")
        path.replace(destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--run-id", required=True, type=UUID)
    parser.add_argument("--objective", required=True)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--receipt", type=Path, help="Optional paid F1-format usage receipt")
    args = parser.parse_args()
    profile = read_profile(args.profile)
    receipt = json.loads(args.receipt.read_bytes()) if args.receipt else None
    with httpx.Client(
        base_url=profile.server,
        headers={"Authorization": "Bearer " + profile.token},
        timeout=45,
        trust_env=False,
    ) as client:

        def read(operation, fields):
            response = client.post("/v1/reads/" + operation, json=fields)
            envelope = response.json()
            if operation == "open" and any(
                item.get("code") == "BODY_LOST" for item in envelope.get("refusals") or []
            ):
                return {"state": "lost"}
            response.raise_for_status()
            return envelope["reply"]

        export_transcript(read, str(args.run_id), args.objective, args.out, receipt)
    sys.stdout.write(f"{args.out}\n")


if __name__ == "__main__":
    main()
