"""Script the source's pressure at one tool boundary and retain each actual model request."""

import argparse
import json
from http.server import ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

from tests.conformance.fixtures.graph_chat_gateway import GraphGateway, submit


class WindowGateway(GraphGateway):
    def decide(self, request):
        messages = request["messages"]
        text = json.dumps(messages, ensure_ascii=False)
        self.prompt_tokens, self.completion_tokens = 80, 12
        tools = {t["function"]["name"]: t["function"] for t in request.get("tools", [])}
        if not tools:
            self.completion_text = (
                "The lookup completed. Submit the evidence file from the workspace."
            )
            self.prompt_tokens = 241
            action = None
        elif tools["submit_output"]["parameters"]["properties"]["output"]["enum"] != ["report"]:
            action = super().decide(request)
        else:
            actions = [c["function"]["name"] for m in messages for c in m.get("tool_calls", [])]
            if "submit_output" in actions:
                action = None
            elif self.completion_text in text or "lookup completed" in text or "ls" in actions:
                action = submit("report", "/report.md")
            elif "write_file" in actions:
                self.prompt_tokens = 735
                action = "ls", {"path": "/"}
            elif any(n.startswith("mcp__") for n in actions):
                action = (
                    "write_file",
                    {
                        "file_path": "/report.md",
                        "content": "Evidence marker "
                        + self.server.marker
                        + "\n"
                        + "Measurement. " * 50,
                    },
                )
            else:
                lookup = next(n for n in tools if n.startswith("mcp__") and n.endswith("__lookup"))
                action = lookup, {}
        dest = self.server.evidence / (uuid4().hex + ".json")
        dest.write_text(
            json.dumps(
                {
                    "model": request["model"],
                    "messages": messages,
                    "action": action,
                    "input_tokens": self.prompt_tokens,
                    "output_tokens": self.completion_tokens,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return action


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--port", type=int, default=18944)
    args = parser.parse_args()
    args.evidence.mkdir(parents=True, exist_ok=True)
    with ThreadingHTTPServer(("127.0.0.1", args.port), WindowGateway) as server:
        server.marker = uuid4().hex
        server.evidence = args.evidence
        server.serve_forever()
