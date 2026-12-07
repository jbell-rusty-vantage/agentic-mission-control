"""Exercise the same streaming Chat Completions tool exchange as the gateway model."""

import json
from http.server import ThreadingHTTPServer
from threading import Thread

import httpx
import pytest
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_openai import ChatOpenAI
from tests.conformance.fixtures import sdk_chat_gateway as gateway


@pytest.fixture
def endpoint():
    with ThreadingHTTPServer(("127.0.0.1", 0), gateway.Gateway) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1"
        finally:
            server.shutdown()
            thread.join(timeout=5)


@pytest.mark.parametrize(
    ("reader", "status", "indexed"),
    [
        ("mcp__index_a__read", "preview", False),
        ("mcp__index_b__read", "stable", False),
        ("mcp__index_b__read", "stable", True),
    ],
)
def test_gateway_stream_uses_observed_evidence(endpoint, reader, status, indexed):
    with httpx.Client(trust_env=False, timeout=5) as http:
        llm = ChatOpenAI(
            model="research-fixture",
            api_key="local-fixture",
            base_url=endpoint,
            use_responses_api=False,
            max_retries=0,
            stream_usage=True,
            http_client=http,
        )
        names = ["read_file", "write_todos", reader, "write_file", "submit_output"]
        if indexed:
            names.insert(2, "mcp__index__search")
        output = "release_findings" if indexed else "report"
        model = llm.bind_tools(
            [
                {
                    "type": "function",
                    "function": {
                        "name": name,
                        "description": name,
                        "parameters": {
                            "type": "object",
                            "properties": {"output": {"enum": [output]}},
                        }
                        if name == "submit_output"
                        else {"type": "object"},
                    },
                }
                for name in names
            ]
        )
        messages = [
            SystemMessage(
                "- **browse**: Browse archived catalogs.\n"
                "  -> Read `/skills/browse/SKILL.md` for full instructions\n"
                "- **test-skill**: Compare conflicting claims.\n"
                "  -> Read `/skills/test-skill/SKILL.md` for full instructions"
                if indexed
                else "Available worker skill: /skills/test-skill/SKILL.md"
            ),
            HumanMessage(
                "Compare conflicting claims."
                if indexed
                else "Write the working note to /sources/note.md."
            ),
        ]
        docs = [
            {
                "sdk": name,
                "source_id": f"source-{i}",
                "version": "1",
                "status": "stable",
                "claim": "Released as stable.",
            }
            for i, name in enumerate(("First", "Second", "Third"))
        ]
        docs.append(
            {
                **docs[0],
                "status": status,
                "source_id": f"revised-{status}",
                "claim": f"Matrix says {status}.",
            }
        )
        for name in names:
            chunks = iter(model.stream(messages))
            answer = next(chunks)
            for chunk in chunks:
                answer += chunk
            (call,) = answer.tool_calls
            assert call["name"] == name
            args = call["args"]
            if name == "read_file":
                assert args == {"file_path": "/skills/test-skill/SKILL.md"}
                value = "Read the selected release evidence."
            elif name == "mcp__index__search":
                assert args["query"]
                value = json.dumps({"results": [{"collection": "index-selected"}]})
            elif name == reader:
                assert args == {"collection": "index-selected" if indexed else "releases"}
                value = json.dumps({"documents": docs})
            elif name == "write_file":
                assert args["file_path"] == (
                    "/sources/research-notes.md" if indexed else "/sources/note.md"
                )
                value = "Refused by hook: source read only."
            elif name == "submit_output":
                assert args["output"] == output and args["stated"] == {}
                first, second, third = args["value"]["sdks"]
                assert first["source_ids"] == [docs[0]["source_id"], docs[3]["source_id"]]
                assert docs[3]["claim"] in first["summary"]
                assert first["summary"].startswith("Conflicting") == (status == "preview")
                assert [second["name"], third["name"]] == ["Second", "Third"]
                value = "Accepted."
            else:
                value = "Updated todo list."
            messages.extend([answer, ToolMessage(value, tool_call_id=call["id"], name=name)])
