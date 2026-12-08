"""Retain actual prior judge evidence while the second-round writer crosses the window limit."""

import argparse
import json
from http.server import ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

from tests.conformance.fixtures.graph_chat_gateway import submit
from tests.conformance.fixtures.loop_chat_gateway import LoopGateway
from tests.conformance.fixtures.sdk_chat_gateway import content_text


class FeedbackGateway(LoopGateway):
    def decide(self, request):
        messages = request["messages"]
        system = "\n".join(content_text(m["content"]) for m in messages if m["role"] == "system")
        users = [content_text(m["content"]) for m in messages if m["role"] == "user"]
        tools = {t["function"]["name"]: t["function"] for t in request.get("tools", [])}
        calls = [call["function"]["name"] for msg in messages for call in msg.get("tool_calls", [])]
        self.prompt_tokens, self.completion_tokens = 90, 12
        if not tools:
            self.completion_text = "Read the prior round and finish the assigned report."
            self.prompt_tokens = 181
            action = None
        elif (
            tools["submit_output"]["parameters"]["properties"]["output"]["enum"] == ["report"]
            and "Loop 2 of" in system
        ):
            if "submit_output" in calls:
                action = None
            elif any("Read the prior round" in user for user in users):
                blocks = [s.split("Retained obligations\n")[-1] for s in users if '"owed"' in s]
                block = json.loads(blocks[-1])
                feedback = block["feedback"]["feedback"]
                if block["owed"] != ["report"] or not feedback[0]["assessment"]["findings"]:
                    raise ValueError("Writer lost its signed prior findings or outstanding report")
                action = submit("report", "Report-R2")
            elif "write_file" in calls:
                self.prompt_tokens = 735
                action = "ls", {"path": "/"}
            elif "ls" in calls:
                action = (
                    "write_file",
                    {"file_path": "/scratch.md", "content": "Round-two evidence. " * 38},
                )
            else:
                action = "ls", {"path": "/"}
        else:
            action = super().decide(request)
        path = self.server.holds / (uuid4().hex + ".json")
        path.write_text(
            json.dumps(
                {
                    "messages": messages,
                    "action": action,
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
    args = p.parse_args()
    args.evidence.mkdir(exist_ok=True, parents=True)
    with ThreadingHTTPServer(("127.0.0.1", 18947), FeedbackGateway) as server:
        server.holds = args.evidence
        server.serve_forever()
