"""Loopback scripted worker model for the chapter 13 output-obligations walk."""

import argparse
import hashlib
import json
import re
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from secrets import token_hex

from tests.conformance.fixtures.sdk_chat_gateway import Gateway, content_text


def submit(name, value):
    return "submit_output", {"output": name, "value": value, "stated": {}}


class GraphGateway(Gateway):
    def tool_call_id(self, request, identifier):
        if request["model"] == "graph-intents":
            prior = sum(len(m.get("tool_calls", [])) for m in request["messages"])
            if prior in (0, 1):
                return "call_replayed_intent"
        return super().tool_call_id(request, identifier)

    def decide(self, request):
        messages = request["messages"]
        human = "\n".join(content_text(m["content"]) for m in messages if m["role"] == "user")
        tools = {item["function"]["name"]: item["function"] for item in request["tools"]}
        outputs = tools["submit_output"]["parameters"]["properties"]["output"]["enum"]
        history = {
            call["id"]: call["function"] for msg in messages for call in msg.get("tool_calls", [])
        }
        replies = {
            history[m["tool_call_id"]]["name"]: content_text(m["content"])
            for m in messages
            if m["role"] == "tool" and m["tool_call_id"] in history
        }
        if request["model"] == "graph-intents":
            prior = sum(len(m.get("tool_calls", [])) for m in messages)
            if prior == 2:
                observed = [
                    m
                    for m in messages
                    if m["role"] == "tool" and m["tool_call_id"] == "call_replayed_intent"
                ]
                result = json.loads(content_text(observed[-1]["content"]))
                if result.get("code") != "OUTPUT_KEY_CONFLICT":
                    raise ValueError("The worker replayed a changed submission without conflict")
                (self.server.folder / "middleware-conflict.json").write_text(
                    json.dumps(
                        {
                            "call_id": "call_replayed_intent",
                            "original_name": "alpha",
                            "changed_name": "beta",
                            "response": result,
                        },
                        indent=2,
                    ),
                    encoding="utf-8",
                )
            sequence = ["alpha", "beta", "alpha", "beta"]
            return submit(sequence[prior], "identical bytes") if prior < len(sequence) else None
        if request.get("model") == "graph-checks":
            duplicate = [{"key": "a"}, {"key": "a"}]
            steps = [
                ("rows", [{}]),
                ("rows", [{"key": "b"}, {"key": "a"}]),
                ("warning", duplicate),
                ("blocking", duplicate),
                ("blocking", [{"key": "a"}, {"key": "b"}]),
                ("small", "ééé"),
                ("small", "éé"),
            ]
            index = sum(c["name"] == "submit_output" for c in history.values())
            return submit(*steps[index]) if index < len(steps) else None
        if request.get("model") == "graph-standards":
            if "submit_output" in replies:
                return None
            if "Reference notes:" not in human:
                if "write_file" not in replies:
                    return "write_file", {
                        "file_path": "/notes.md",
                        "content": "Notes marker " + self.server.marker,
                    }
                self.server.pause("person")
                return submit("out", "Prepared the scoped notes.")
            opened = {
                json.loads(history[m["tool_call_id"]]["arguments"])["reference"]: json.loads(
                    content_text(m["content"])
                )["content"]
                for m in messages
                if m["role"] == "tool"
                and history.get(m["tool_call_id"], {}).get("name") == "open_reference"
            }
            values = {}
            for name in ("notes", "trace"):
                ref = re.search(r"Reference " + name + r": (\S+)", human).group(1)
                if ref not in opened:
                    return "open_reference", {"reference": ref}
                values[name] = opened[ref]
            answer = json.loads(human.split("Input answers:\n", 1)[1].split("\n\n", 1)[0])[0]
            return submit(
                "out",
                values["notes"]
                + " trace="
                + json.loads(values["trace"])["index"]["hash"]
                + " answer="
                + answer["answer_ref"],
            )
        if "findings" in outputs and "report" in outputs:
            if "submit_output" not in replies:
                return submit("findings", {"accepted": True, "score": 70, "progress": True})
            if "still owed: report" not in human:
                return None
            self.server.pause("repair")
            if "write_file" not in replies:
                return "write_file", {
                    "file_path": "/evidence.md",
                    "content": "Evidence marker " + self.server.marker,
                }
            return submit("report", "/evidence.md")
        if request["model"] == "graph-race" and "ready" in outputs:
            lookup = next(
                name for name in tools if name.startswith("mcp__") and name.endswith("__lookup")
            )
            if lookup not in replies:
                return lookup, {}
            if "write_file" not in replies:
                return "write_file", {
                    "file_path": "/report.md",
                    "content": "Evidence marker " + self.server.marker,
                }
            prior = sum(c["name"] == "submit_output" for c in history.values())
            if prior < 2:
                return submit("report", "/report.md")
            return submit("ready", "complete") if prior == 2 else None
        if outputs == ["report"]:
            lookup = next(
                name for name in tools if name.startswith("mcp__") and name.endswith("__lookup")
            )
            needed = 3 if request["model"] == "graph-paged" else 1
            if request["model"] == "graph-empty":
                needed = 0
            if sum(call["name"] == lookup for call in history.values()) < needed:
                return lookup, {}
            if "write_file" not in replies:
                return "write_file", {
                    "file_path": "/report.md",
                    "content": "Evidence marker " + self.server.marker,
                }
            return submit("report", "/report.md")
        if outputs == ["label"]:
            return submit("label", "audit complete")
        if outputs == ["notice"]:
            return submit("notice", "handoff unavailable")
        if outputs == ["handoff"]:
            if request["model"] == "graph-race" and "read_source_transcript" in replies:
                self.server.pause("edit")
            if "submit_output" in replies:
                return None
            if "read_file" not in replies:
                return "read_file", {"file_path": re.search(r"File report: (\S+)", human).group(1)}
            if "read_source_transcript" not in replies:
                return "read_source_transcript", {"offset": 0}
            pages = [
                json.loads(content_text(m["content"]))
                for m in messages
                if m["role"] == "tool"
                and history.get(m["tool_call_id"], {}).get("name") == "read_source_transcript"
            ]
            if pages[-1]["next"] is not None:
                return "read_source_transcript", {"offset": pages[-1]["next"]}
            observations = []
            for page in pages:
                for row in page["entries"]:
                    result = row["result"]
                    while isinstance(result, str):
                        try:
                            result = json.loads(result)
                        except ValueError:
                            break
                    if isinstance(result, list):
                        result = result[0]["text"]
                    if isinstance(result, dict):
                        result = result.get("result", result.get("content", result))
                    observations.append({"text": str(result)[:240], "citations": [row["citation"]]})
            if request["model"] in ("graph-citation", "graph-optional"):
                observations[0]["citations"][0]["position"] += 1
            if request["model"] == "graph-oversize":
                observations *= 12
            return submit(
                "handoff",
                {
                    "summary": "Open the original evidence file.",
                    "sources": pages[0]["sources"],
                    "observations": observations,
                    "gaps": [] if observations else ["No permitted lookup result."],
                },
            )
        if outputs == ["result"]:
            if "read_file" not in replies:
                return "read_file", {"file_path": re.search(r"File report: (\S+)", human).group(1)}
            marker = re.search(r"Evidence marker ([a-f0-9]{32})", replies["read_file"]).group(1)
            notes = (
                json.JSONDecoder().raw_decode(human.split("Input notes:\n", 1)[1])[0]
                if "Input notes:\n" in human
                else {}
            )
            observations = notes.get("observations", [])
            cited = " ".join(f"{row['text']} [{row['citations'][0]['id']}]" for row in observations)
            gap = (
                human.split("Input gap:\n", 1)[1].splitlines()[0] if "Input gap:\n" in human else ""
            )
            return submit("result", f"marker={marker} " + (cited or gap or "No caveat supplied."))
        if "File evidence:" in human:
            if "read_file" not in replies:
                path = re.search(r"File evidence: (\S+)", human).group(1)
                return "read_file", {"file_path": path}
            marker = re.search(r"Evidence marker ([a-f0-9]{32})", replies["read_file"]).group(1)
            fields = json.JSONDecoder().raw_decode(human.split("Input findings:\n", 1)[1])[0]
            return submit(
                "out",
                f"marker={marker} score={fields['score']} "
                f"accepted={str(fields['accepted']).lower()}",
            )
        instruction = "\n".join(
            content_text(m["content"]) for m in messages if m["role"] in {"system", "developer"}
        )
        if "Create evidence.txt" in instruction:
            if "write_file" not in replies:
                return "write_file", {
                    "file_path": "/evidence.txt",
                    "content": "workspace-" + self.server.marker,
                }
            if "read_file" not in replies:
                return "read_file", {"file_path": "/evidence.txt"}
            content = re.search(r"workspace-[0-9a-f]{32}", replies["read_file"]).group()
            return submit("out", hashlib.sha256(content.encode()).hexdigest())
        if "Read evidence.txt" in instruction:
            reads = [
                (
                    json.loads(history[m["tool_call_id"]]["arguments"])["file_path"],
                    content_text(m["content"]),
                )
                for m in messages
                if m["role"] == "tool"
                and history.get(m["tool_call_id"], {}).get("name") == "read_file"
            ]
            opened = dict(reads)
            if "/evidence.txt" not in opened:
                return "read_file", {"file_path": "/evidence.txt"}
            content = re.search(r"workspace-[0-9a-f]{32}", opened["/evidence.txt"]).group()
            digest = hashlib.sha256(content.encode()).hexdigest()
            path = re.search(r"File checksum: (\S+)", human)
            if path and path[1] not in opened:
                return "read_file", {"file_path": path[1]}
            if "checksum:" in human and digest not in (opened.get(path[1], "") if path else human):
                raise ValueError("Restored bytes disagree with delivered checksum")
            return submit("out", content + " " + digest)
        if outputs == ["out"]:
            self.server.pause("audit")
            return submit("out", "audit complete")
        raise ValueError(f"No scripted response for declared outputs {outputs}")


class GraphServer(ThreadingHTTPServer):
    def __init__(self, port, folder):
        super().__init__(("127.0.0.1", port), GraphGateway)
        self.folder = folder
        self.marker = token_hex(16)

    def pause(self, name):
        (self.folder / (name + ".reached")).touch()
        deadline = time.monotonic() + 85
        while not (self.folder / (name + ".release")).exists():
            if time.monotonic() > deadline:
                raise ValueError(f"Fixture hold {name} expired")
            time.sleep(0.1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18896)
    parser.add_argument("--holds", required=True, type=Path)
    args = parser.parse_args()
    args.holds.mkdir(parents=True, exist_ok=False)
    with GraphServer(args.port, args.holds) as server:
        print("Scripted graph worker model ready", flush=True)
        server.serve_forever()
