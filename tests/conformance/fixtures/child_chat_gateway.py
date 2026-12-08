"""Deterministic OpenAI-compatible counterpart to the interactive-child stage."""

import argparse
import json
from http.server import ThreadingHTTPServer
from pathlib import Path
from time import sleep
from uuid import uuid4

from tests.conformance.fixtures.graph_chat_gateway import GraphGateway, submit


class ChildGateway(GraphGateway):
    def decide(self, request):
        msgs = request["messages"]
        available = [item["function"]["name"] for item in request.get("tools", [])]
        history = [c["function"]["name"] for m in msgs for c in m.get("tool_calls", [])]
        human = [str(m["content"]) for m in msgs if m["role"] == "user"]
        self.prompt_tokens, self.completion_tokens = 90, 12
        self.completion_text = "Complete."
        scenario = next((str(m["content"]) for m in msgs if m["role"] == "system"), "")
        if not available:
            self.completion_text = "Searched 2.x release details; continue the report."
            self.prompt_tokens = 170
            action = None
        elif "subagent_spawn" in available and "capacity demonstration" in scenario:
            tasks = [
                (
                    "subagent_spawn",
                    {
                        "profile": "searcher",
                        "name": "reader",
                        "objective": "Find release versions.",
                    },
                ),
                ("subagent_wait", {"names": ["reader"], "seconds": 10}),
                (
                    "task",
                    {
                        "subagent_type": "searcher",
                        "description": "Native allocation while reader is live.",
                    },
                ),
                ("subagent_close", {"name": "reader"}),
                (
                    "task",
                    {
                        "subagent_type": "searcher",
                        "description": "Native allocation after reader is closed.",
                    },
                ),
            ]
            if len(history) < len(tasks):
                action = tasks[len(history)]
            elif len(history) == len(tasks):
                evidence = str(msgs)
                action = submit(
                    "report",
                    " | ".join(x for x in ("SUBAGENT_CEILING", "Native report") if x in evidence),
                )
            else:
                action = None
        elif "subagent_spawn" in available and "parent stop drill" in scenario:
            if not history:
                action = (
                    "subagent_spawn",
                    {
                        "profile": "searcher",
                        "name": "reader",
                        "objective": "Stay at the stop checkpoint.",
                    },
                )
            else:
                action = "subagent_wait", {"names": ["reader"], "seconds": 30}
        elif "subagent_spawn" in available:
            steps = [
                (
                    "subagent_spawn",
                    {
                        "profile": "searcher",
                        "name": "reader",
                        "objective": "Find release versions.",
                    },
                ),
                ("subagent_wait", {"names": ["reader"], "seconds": 30}),
                ("subagent_send", {"name": "reader", "message": "Use the 2.x release series."}),
                ("subagent_wait", {"names": ["reader"], "seconds": 30}),
                (
                    "task",
                    {
                        "subagent_type": "searcher",
                        "description": "Independently identify the patch series.",
                    },
                ),
                (
                    "subagent_resume",
                    {"name": "reader", "message": "Look for preliminary patch details."},
                ),
                ("subagent_status", {"names": ["reader"]}),
                ("subagent_interrupt", {"name": "reader"}),
                (
                    "subagent_resume",
                    {"name": "reader", "message": "Now return the verified patch detail."},
                ),
                ("subagent_wait", {"names": ["reader"], "seconds": 30}),
                ("subagent_wait", {"names": ["reader"], "seconds": 30}),
                ("subagent_close", {"name": "reader"}),
            ]
            evidence = str(msgs)
            if len(history) < len(steps):
                action = steps[len(history)]
            elif len(history) == len(steps):
                required = [
                    "Which release series?",
                    "2.1 and 2.2",
                    "Native report",
                    "Verified patch 2.2.1",
                ]
                action = submit("report", " | ".join(item for item in required if item in evidence))
            else:
                action = None
        elif "subagent_ask_back" in available:
            if "stop checkpoint" in human[-1]:
                (self.server.evidence / "stop.reached").touch()
                for _ in range(300):
                    if (self.server.evidence / "stop.release").exists():
                        break
                    sleep(0.1)
                self.completion_text = "Late reply from stopped child."
                action = None
            elif "preliminary" in human[-1]:
                sleep(4)
                self.completion_text = "Superseded patch detail."
                action = None
            elif "verified patch" in human[-1]:
                self.completion_text = "Verified patch 2.2.1"
                action = None
            elif (
                self.server.pressure
                and any("2.x" in user for user in human)
                and "write_file" not in history
                and not any("Searched 2.x" in user for user in human)
            ):
                action = (
                    "write_file",
                    {"file_path": "/stage-notes.md", "content": "Release evidence log. " * 39},
                )
            elif self.server.pressure and "write_file" in history and "ls" not in history:
                self.prompt_tokens = 735
                action = "ls", {"path": "/"}
            elif any("2.x" in user for user in human):
                self.completion_text = "2.1 and 2.2"
                action = None
            else:
                action = "subagent_ask_back", {"question": "Which release series?"}
        else:
            self.completion_text = "Native report for the patch series"
            action = None
        (self.server.evidence / (uuid4().hex + ".json")).write_text(
            json.dumps(
                {
                    "tools": available,
                    "messages": msgs,
                    "action": action,
                    "text": self.completion_text,
                    "input_tokens": self.prompt_tokens,
                    "output_tokens": self.completion_tokens,
                }
            ),
            encoding="utf-8",
        )
        return action


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("evidence", type=Path)
    p.add_argument("--port", type=int, default=18945)
    p.add_argument("--pressure", action="store_true")
    args = p.parse_args()
    args.evidence.mkdir(parents=True, exist_ok=True)
    with ThreadingHTTPServer(("127.0.0.1", args.port), ChildGateway) as server:
        server.pressure = args.pressure
        server.evidence = args.evidence
        server.serve_forever()
