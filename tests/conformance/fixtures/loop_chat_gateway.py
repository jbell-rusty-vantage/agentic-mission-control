"""Loopback model reads the previous report and changes its verdict on those bytes."""

import argparse
import json
import re
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from secrets import token_hex

from tests.conformance.fixtures.graph_chat_gateway import submit
from tests.conformance.fixtures.sdk_chat_gateway import Gateway, content_text


def judged_submit(name, value, messages):
    """Copy only evidence refs exposed in this judge's sealed brief."""
    text = "\n".join(
        content_text(message["content"])
        for message in messages
        if message["role"] in ("user", "system", "developer")
    )
    found = re.search(r"JUDGE_BINDINGS (\{[^\n]+\})", text)
    if found is None:
        raise ValueError("Judge has no sealed assessment brief")
    brief = json.loads(found[1])
    refs = [s["revision"] or s["hash"] for s in brief["subjects"]]
    yes = value["score"] * len(brief["dimensions"]) // 100
    findings = [
        {
            "dimension": dimension,
            "result": "yes" if i < yes else "no",
            "text": "Assessment of the displayed subject against " + dimension,
            "evidence_refs": refs,
        }
        for i, dimension in enumerate(brief["dimensions"])
    ]
    assessment = {
        "rubric": brief["rubric_hash"],
        "evaluator": brief["evaluator_hash"],
        "decision": "accept" if value["accepted"] else "reject",
        "progress": value["progress"],
        "findings": findings,
    }
    return "submit_output", {"output": name, "value": value, "stated": {"assessment": assessment}}


class LoopGateway(Gateway):
    def decide(self, request):
        messages = request["messages"]
        if not request.get("tools") and "Summarize the recorded work" in str(
            messages[0].get("content")
        ):
            self.completion_text = "The source file was opened. The reader still owes its answer."
            return None
        standing = "\n".join(
            content_text(m["content"]) for m in messages if m["role"] in {"system", "developer"}
        )
        newest = max((i for i, m in enumerate(messages) if m["role"] == "user"), default=0)
        if "Loop 2 of" in standing and "(continue)" in standing:
            if not any(
                "Report-R1" in json.dumps(m.get("tool_calls", [])) for m in messages[:newest]
            ):
                raise ValueError("Continued writer did not receive its prior provider conversation")
        # Steering inserts new user messages into an existing turn. Keep its tool results.
        active = (
            messages
            if "Open the source file, then the correction file" in standing
            else messages[newest:]
        )
        human = "\n".join(content_text(m["content"]) for m in messages if m["role"] == "user")
        calls = {
            call["id"]: call["function"]
            for message in active
            for call in message.get("tool_calls", [])
        }
        results = [
            (calls[m["tool_call_id"]], content_text(m["content"]))
            for m in active
            if m["role"] == "tool" and m["tool_call_id"] in calls
        ]
        tools = {tool["function"]["name"]: tool["function"] for tool in request["tools"]}
        names = tools["submit_output"]["parameters"]["properties"]["output"]["enum"]
        if any(call["name"] == "submit_output" for call, _ in results):
            if "guard" in names and any(
                json.loads(call["arguments"]).get("output") == "result"
                and "true" in json.dumps(json.loads(call["arguments"]).get("value", {})).lower()
                for call, _ in results
                if call["name"] == "submit_output"
            ):
                (self.server.holds / "pass.reached").touch()
                deadline = time.monotonic() + 90
                while not (self.server.holds / "pass.release").is_file():
                    if time.monotonic() >= deadline:
                        raise ValueError("passing verdict hold expired")
                    time.sleep(0.1)
            if "guard" in names and not any(
                json.loads(c["arguments"]).get("output") == "guard"
                for c, _ in results
                if c["name"] == "submit_output"
            ):
                return submit("guard", "finish")
            return None
        opened = {
            json.loads(call["arguments"])["file_path"]: value
            for call, value in results
            if call["name"] == "read_file"
        }
        if names == ["source"]:
            return submit("source", "source-" + token_hex(16))
        if names == ["lesson"]:
            lesson = "Course: inspect a point."
            if "Add example P7." in human + standing:
                lesson += " Example: P7."
            if "Cite E2." in human + standing:
                lesson += " Cite: E2."
            return submit("lesson", lesson + "\n")
        if names == ["answer"]:
            files = re.findall(r"File (source|correction|B): (\S+)", human)
            for binding, path in files:
                if path not in opened:
                    if binding == "source" and (self.server.holds / "reader.armed").exists():
                        (self.server.holds / "reader.reached").touch()
                        deadline = time.monotonic() + 90
                        while not (self.server.holds / "reader.release").is_file():
                            if time.monotonic() >= deadline:
                                raise ValueError("reader hold expired")
                            time.sleep(0.1)
                    return "read_file", {"file_path": path}
            for binding, path in reversed(files):
                match = re.search(r"(?:source|correction)-[a-f0-9]{32}", opened[path])
                if match:
                    return submit("answer", match.group())
                if binding in {"B", "correction"} and re.search(r"\bB0\b", opened[path]):
                    return submit("answer", "B0")
            raise ValueError("No transferable marker in received file")
        for path in re.findall(r"File (?:prior|subject|chosen|history|report): (\S+)", human):
            if path not in opened:
                return "read_file", {"file_path": path}
        content = human + "\n" + "\n".join(opened.values())
        if names == ["report"]:
            return submit("report", "Report-R2" if "Report-R1" in content else "Report-R1")
        if "result" in names:
            accepted = "Report-R2" in content
            value = {"accepted": accepted, "score": 70 if accepted else 40, "progress": accepted}
            if request["model"] == "session2-independent-judge":
                return judged_submit("result", value, messages)
            return submit("result", value)
        if names == ["out"]:
            for outcome in ("Report-R2", "Report-R1"):
                if outcome in content:
                    return submit("out", outcome)
            raise ValueError("The reader did not receive a selected report")
        raise ValueError(f"unknown output obligations {names}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18934)
    parser.add_argument("--holds", required=True, type=Path)
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.port), LoopGateway) as server:
        args.holds.mkdir(parents=True, exist_ok=True)
        server.holds = args.holds
        server.serve_forever()
