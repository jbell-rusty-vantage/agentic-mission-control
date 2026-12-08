"""Scripted model for the Chapter 13 research, echo and parallel-root carriers."""

import json
import re

from tests.conformance.fixtures.sdk_chat_gateway import Gateway, content_text


def submission(name, value, points=None):
    return "submit_output", {
        "output": name,
        "value": value,
        "stated": {"line": "Fixture evidence", "points": points or [], "limits": []},
    }


def render_report(claims, gaps):
    positions = {r["position"]: r for r in claims}
    missing = [r["key"] for r in gaps["items"] if r["status"] != "accepted"]
    claim = positions["supports"]["claim"]
    if positions["disputes"]["claim"] != claim:
        raise ValueError("Different claims cannot be combined")

    def evidence(position):
        row = positions[position]
        if row["support"] != len(set(row["evidence_ids"])):
            raise ValueError("Inconsistent evidence count")
        return " ".join(row["evidence_ids"])

    return (
        f"# Evidence\n{claim}: supports {evidence('supports')}; disputes {evidence('disputes')}. "
        f"Missing {', '.join(missing)}.\n" + "." * 70000
    )


class ResearchGateway(Gateway):
    def log_message(self, *args):
        pass

    def decide(self, request):
        messages = request["messages"]
        human = "\n".join(content_text(m["content"]) for m in messages if m["role"] == "user")
        tools = {t["function"]["name"]: t["function"] for t in request["tools"]}
        outputs = tools["submit_output"]["parameters"]["properties"]["output"]["enum"]
        calls = {c["id"]: c["function"] for m in messages for c in m.get("tool_calls", ())}
        replies = {
            calls[m["tool_call_id"]]["name"]: content_text(m["content"])
            for m in messages
            if m["role"] == "tool" and m["tool_call_id"] in calls
        }
        prior = [
            json.loads(c["arguments"])["output"]
            for c in calls.values()
            if c["name"] == "submit_output"
        ]
        if outputs == ["topic"]:
            return submission("topic", "sdk") if not prior else None
        if outputs == ["out"] and "Input reply:\n" in human:
            reply = human.split("Input reply:\n", 1)[1].splitlines()[0]
            return submission("out", reply) if not prior else None
        if outputs == ["out"]:
            self.server.barrier.wait(45)
            return submission("out", "Root completed.") if not prior else None
        if outputs == ["answer"]:
            return (
                submission("answer", human.split("Input topic:\n", 1)[1].splitlines()[0])
                if not prior
                else None
            )
        if outputs == ["sdks"]:
            if "OpenAI SDK release evidence" not in human:
                raise ValueError("Missing launch topic")
            if not prior:
                return submission(
                    "sdks",
                    [{"key": k} for k in "cab"],
                    [{"text": "First planned SDK", "anchor": {"index": 0}}],
                )
            return None
        if "findings" in outputs:
            key = json.JSONDecoder().raw_decode(human.split("Input sdk:\n", 1)[1])[0]["key"]
            if key == "a" and not self.server.barrier.wait(90):
                raise ValueError("No committed acceptance of b")
            if "report" not in prior:
                return submission("report", f"{key} checked")
            if "gaps" not in prior:
                return submission("gaps", {"missing": []})
            if "findings" not in prior or (
                key == "c" and prior.count("findings") == 1 and "still owed" in human
            ):
                rows = [
                    {"id": f"{key}1", "claim": "X", "position": "supports", "evidence_ids": ["E1"]}
                ]
                if key == "a":
                    rows[0]["evidence_ids"] = ["E1", "E1", "E2"]
                elif key == "b":
                    rows.append(
                        {"id": "b2", "claim": "X", "position": "disputes", "evidence_ids": ["E3"]}
                    )
                elif key == "c":
                    del rows[0]["id"]
                return submission("findings", rows)
            return None
        if outputs == ["synthesis"]:
            if "read_file" not in replies:
                return "read_file", {"file_path": re.search(r"File claims: (\S+)", human)[1]}
            raw = re.sub(r"^@@ lines \d+-\d+ of \d+ @@\r?\n", "", replies["read_file"])
            claims = json.loads(raw)
            gaps = json.JSONDecoder().raw_decode(human.split("Input gaps:\n", 1)[1])[0]
            content = render_report(claims, gaps)
            writes = {
                json.loads(c["arguments"])["file_path"]
                for c in calls.values()
                if c["name"] == "write_file"
            }
            missing = [r["key"] for r in gaps["items"] if r["status"] == "failed"]
            if "/notes.md" not in writes:
                return "write_file", {
                    "file_path": "/notes.md",
                    "content": "Deduplicated E1; " + ", ".join(missing) + " not searched",
                }
            if "/synthesis.md" not in writes:
                return "write_file", {"file_path": "/synthesis.md", "content": content}
            if not prior:
                return submission(
                    "synthesis",
                    "/synthesis.md",
                    [{"text": "Evidence summary", "anchor": {"heading": "Evidence"}}],
                )
            return None
        raise ValueError(f"Unexpected contracted outputs {outputs!r}")
