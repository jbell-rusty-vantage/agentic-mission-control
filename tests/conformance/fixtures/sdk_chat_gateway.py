"""Deterministic Chat Completions fixture for a three-SDK worker run on loopback."""

import argparse
import hashlib
import json
import re
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def content_text(content):
    if isinstance(content, str):
        return content
    return "\n".join(
        block["text"] for block in content if isinstance(block, dict) and "text" in block
    )


def records_from(reply, field):
    if isinstance(reply, str):
        return records_from(json.loads(reply), field)
    if isinstance(reply, list):
        for block in reply:
            if isinstance(block, dict) and "text" in block:
                return records_from(block["text"], field)
    elif isinstance(reply, dict):
        if isinstance(reply.get(field), list):
            return reply[field]
        for key in ("structuredContent", "content", "result", "text"):
            if key in reply:
                return records_from(reply[key], field)
    raise ValueError(f"The selected tool returned no {field}")


def documents_from(reply):
    return records_from(reply, "documents")


def cited_report(documents):
    grouped = defaultdict(list)
    for doc in documents:
        if any(
            not isinstance(doc.get(k), str) or not doc[k]
            for k in ("sdk", "source_id", "version", "status", "claim")
        ):
            raise ValueError("Incomplete release document")
        grouped[doc["sdk"]].append(doc)
    if len(grouped) != 3:
        raise ValueError("The selected reader must supply evidence for three SDKs")
    sdks = []
    for sdk, records in grouped.items():
        statuses = defaultdict(set)
        for record in records:
            statuses[record["version"]].add(record["status"])
        conflict = any(len(values) > 1 for values in statuses.values())
        summary = (
            "Conflicting release claims. "
            if conflict
            else "No conflicting release claims observed. "
        )
        summary += " ".join(f"{r['claim']} [{r['source_id']}]" for r in records)
        sdks.append(
            {
                "name": sdk,
                "summary": summary,
                "source_ids": list(dict.fromkeys(r["source_id"] for r in records)),
            }
        )
    return {"sdks": sdks}


def skill_path(prompt, brief):
    paths = set(re.findall(r"/skills/[\w./-]+/SKILL\.md", prompt))
    if len(paths) == 1:
        return paths.pop()
    candidates = re.findall(
        r"^- \*\*[^\n]+?\*\*: ([^\n]+)\n(?:  -> Allowed tools: [^\n]+\n)?"
        r"  -> Read `(/skills/[\w./-]+/SKILL\.md)`",
        prompt,
        re.MULTILINE,
    )
    if not candidates:
        raise ValueError("No mounted skill description and path in the worker context")

    def words(text):
        return {w[:6] for w in re.findall(r"[a-z]{3,}", text.casefold())}

    relevant = words(brief)
    return max(candidates, key=lambda item: len(words(item[0]) & relevant))[1]


def next_call(request):
    tools = {t["function"]["name"]: t["function"] for t in request["tools"]}
    messages = request["messages"]
    calls = {c["id"]: c["function"]["name"] for m in messages for c in m.get("tool_calls", [])}
    replies = {
        calls[m["tool_call_id"]]: m["content"]
        for m in messages
        if m["role"] == "tool" and m["tool_call_id"] in calls
    }
    prompt = "\n".join(
        content_text(m["content"]) for m in messages if m["role"] in ("system", "developer", "user")
    )
    if "read_file" not in replies:
        brief = " ".join(content_text(m["content"]) for m in messages if m["role"] == "user")
        call = ("read_file", {"file_path": skill_path(prompt, brief)})
    elif "write_todos" not in replies and "write_todos" in tools:
        call = (
            "write_todos",
            {"todos": [{"content": "Read the release evidence", "status": "in_progress"}]},
        )
    else:
        readers = [name for name in tools if name.startswith("mcp__") and name.endswith("__read")]
        if len(readers) != 1:
            raise ValueError("Expected exactly one selected release reader")
        (reader,) = readers
        search = next(
            (name for name in tools if name.startswith("mcp__") and name.endswith("__search")), None
        )
        if search and search not in replies:
            call = (search, {"query": "corrected SDK release matrix"})
        elif reader not in replies:
            if search:
                results = records_from(replies[search], "results")
                (collection,) = {result["collection"] for result in results}
            else:
                collection = "releases"
            call = (reader, {"collection": collection})
        elif "write_file" not in replies:
            paths = re.findall(r"/sources/[\w.-]+", prompt)
            note = paths[-1].rstrip(".") if paths else "/sources/research-notes.md"
            call = (
                "write_file",
                {"file_path": note, "content": "Release notes reviewed."},
            )
        elif "submit_output" not in replies:
            (output,) = tools["submit_output"]["parameters"]["properties"]["output"]["enum"]
            call = (
                "submit_output",
                {
                    "output": output,
                    "value": cited_report(documents_from(replies[reader])),
                    "stated": {},
                },
            )
        else:
            return None
    if call[0] not in tools:
        raise ValueError(f"Missing worker tool {call[0]}")
    return call


class Gateway(BaseHTTPRequestHandler):
    decide = staticmethod(next_call)
    completion_text = "Complete."
    prompt_tokens = 0
    completion_tokens = 0

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= 4_000_000:
                raise ValueError("Invalid request size")
            body = self.rfile.read(length)
            request = json.loads(body)
            action = self.decide(request)
        except (KeyError, TypeError, ValueError) as error:
            self.send_error(400, str(error))
            return
        identifier = hashlib.sha256(body).hexdigest()[:20]
        common = {"id": "chatcmpl-" + identifier, "created": 1, "model": request["model"]}
        message = {"role": "assistant"}
        finish = "stop"
        if action:
            name, args = action
            message["tool_calls"] = [
                {
                    "id": self.tool_call_id(request, identifier),
                    "type": "function",
                    "function": {"name": name, "arguments": json.dumps(args)},
                }
            ]
            finish = "tool_calls"
        else:
            message["content"] = self.completion_text
        usage = {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.prompt_tokens + self.completion_tokens,
        }
        self.send_response(200)
        if request.get("stream"):
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            if action:
                message["tool_calls"][0]["index"] = 0
            chunks = [
                [{"index": 0, "delta": message, "finish_reason": None}],
                [{"index": 0, "delta": {}, "finish_reason": finish}],
            ]
            for choices in chunks:
                self.event({**common, "object": "chat.completion.chunk", "choices": choices})
            if request.get("stream_options", {}).get("include_usage"):
                self.event(
                    {**common, "object": "chat.completion.chunk", "choices": [], "usage": usage}
                )
            self.wfile.write(b"data: [DONE]\n\n")
        else:
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(
                json.dumps(
                    {
                        **common,
                        "object": "chat.completion",
                        "choices": [{"index": 0, "message": message, "finish_reason": finish}],
                        "usage": usage,
                    }
                ).encode()
            )

    def tool_call_id(self, request, identifier):
        return "call_" + identifier

    def event(self, value):
        self.wfile.write(("data: " + json.dumps(value) + "\n\n").encode())
        self.wfile.flush()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8796)
    with ThreadingHTTPServer(("127.0.0.1", parser.parse_args().port), Gateway) as server:
        server.serve_forever()
