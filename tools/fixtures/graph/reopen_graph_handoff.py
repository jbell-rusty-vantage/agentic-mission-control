"""Independently reopen the two cited-handoff arms with an authorized MC profile."""

import argparse
import base64
import hashlib
import json
from pathlib import Path

from tools.dev.runs import Client

from mission_control.adapters.local.missionctl_profile import read_profile_file


def reopen(client, run, stage, name, *, attempt=1, revision_number=1):
    fields = {
        "run_id": run,
        "address": stage,
        "attempt": attempt,
        "output": name,
        "revision": revision_number,
    }
    revision = client.call("run_output", fields)["revision"]
    if not revision or revision.get("acceptance_position") is None:
        raise ValueError(f"Missing accepted revision at {stage}.{name}")
    data = bytearray()
    while True:
        reply = client.call("run_output_body", fields | {"offset": len(data), "limit": 37})
        if reply["state"] != "available" or reply["revision_ref"] != revision["revision_id"]:
            raise ValueError(f"Failed to reopen {stage}.{name} at the sealed revision")
        data.extend(base64.b64decode(reply["data_base64"], validate=True))
        if reply["next_offset"] is None:
            break
        if reply["next_offset"] != len(data) or not reply["returned_bytes"]:
            raise ValueError("Nonadvancing body cursor")
    if "sha256:" + hashlib.sha256(data).hexdigest() != revision["hash"]:
        raise ValueError("Reopened bytes disagree with revision hash")
    return revision, data.decode("utf-8")


def inspect(client, run, enabled):
    info = client.call("run_show", {"run_id": run})
    if not info["accepted"]:
        raise ValueError("Run has no accepted product")
    source, report = reopen(client, run, "investigate", "report")
    final, answer = reopen(client, run, "read", "result")
    marker = report.split("Evidence marker ")[1].strip()
    if marker not in answer or "preview channel only" in report:
        raise ValueError("Marker or source isolation check failed")
    result = {"run": run, "source": source, "reader": final, "report": report, "answer": answer}
    if enabled:
        revision, data = reopen(client, run, "prepare_reader", "handoff")
        notes = json.loads(data)
        if {ref["id"] for ref in notes["sources"]} != {source["revision_id"]}:
            raise ValueError("Writer cited a different source revision")
        (observation,) = notes["observations"]
        (citation,) = observation["citations"]
        original = client.call("run_entry", {"run_id": run, "address": citation["id"]})
        if citation["run"] != run or original["state"] != "present":
            raise ValueError("Cited producer entry could not be independently reopened")
        if (
            json.loads(original["text"])["result"] != observation["text"]
            or observation["text"] not in answer
            or citation["id"] not in answer
        ):
            raise ValueError("Reader answer disagrees with the producer's actual lookup response")
        result.update(notes_revision=revision, citation=citation, quoted=observation["text"])
    elif "preview channel only" in answer or "No caveat supplied." not in answer:
        raise ValueError("The control received enrichment")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile-file", required=True, type=Path)
    parser.add_argument("--on", required=True)
    parser.add_argument("--off", required=True)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    client = Client(read_profile_file(args.profile_file))
    try:
        on = inspect(client, args.on, True)
        off = inspect(client, args.off, False)
    finally:
        client.http.close()
    if on["report"] != off["report"] or on["source"]["revision_id"] == off["source"]["revision_id"]:
        raise ValueError("Expected equal bytes and different per-run identities")
    args.out.write_text(
        json.dumps({"enabled": on, "disabled": off}, indent=2) + "\n", encoding="utf-8"
    )
    print(f"Reopened both products, their distinct revisions and the original citation: {args.out}")


if __name__ == "__main__":
    main()
