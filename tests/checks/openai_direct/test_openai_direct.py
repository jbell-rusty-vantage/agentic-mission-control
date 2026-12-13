"""Defect: an SDK upgrade can silently change accepted inputs and provider serialization."""

import base64
import json
import sqlite3
from pathlib import Path

import httpx2
import openai
import pytest

pytest.importorskip("mc_openai", reason="Run in the isolated mission-control-openai project")

from mc_openai.batch import prepare
from mc_openai.catalog import CALLS, Refused, discover, schema, validate
from mc_openai.inputs import Bindings
from mc_openai.provider import execute
from mc_openai.responses import MULTI_AGENT
from mc_openai.session import Journal, Turn

EXAMPLES = Path(__file__).resolve().parents[3] / "packages" / "mission-control-openai" / "examples"
MODEL = "gpt-6-luna"
URL = "https://example.org/mcp"


def turn(call, *, step="first", **args):
    return Turn(session="trial", goal="Review one document", step=step, call=call, args=args)


@pytest.fixture
def journal():
    with sqlite3.connect(":memory:") as connection:
        yield Journal(connection, "test-key")
    connection.close()


def send(journal, request, handler, env=None):
    with openai.OpenAI(
        api_key="test",
        max_retries=0,
        http_client=httpx2.Client(transport=httpx2.MockTransport(handler)),
    ) as client:
        return execute(request, journal, Bindings(env or {}, True), client, lambda event: None)


def test_capabilities_match_pinned_sdk():
    for name in discover()["calls"]:
        shape = schema(name)
        assert shape["additionalProperties"] is False
        assert (
            not {"extra_headers", "extra_body", "extra_query", "timeout"}
            & shape["properties"].keys()
        )
    assert "beta.agents.sessions.create" not in CALLS
    assert "multi_agent" in schema("beta.responses.create")["properties"]
    assert "prompt_cache_options" in schema("decisions.create")["properties"]
    assert "/v1/videos" not in schema("batches.create")["properties"]["endpoint"]["enum"]


@pytest.mark.parametrize("path", sorted((EXAMPLES).glob("*.json")))
def test_examples_validate_offline(path, journal):
    request = Turn.model_validate_json(path.read_bytes())
    assert execute(request, journal, Bindings({}, False), None, pytest.fail)["state"] == "validated"


def test_decision_constraints():
    for question in [
        {"type": "choice", "instructions": "Pick", "choices": [{"value": "yes"}, {"value": "yes"}]},
        {"type": "score", "instructions": "Rate", "levels": [{"label": "only"}]},
    ]:
        with pytest.raises(Refused):
            validate(
                "decisions.create", {"model": MODEL, "input": "hello", "questions": [question]}
            )


def test_truncated_stream_is_uncertain(journal):
    def handler(request):
        return httpx2.Response(
            200, headers={"content-type": "text/event-stream"}, content=b"data: [DONE]\n\n"
        )

    request = turn("responses.create", model=MODEL, input="hello", stream=True)
    with pytest.raises(Refused, match="terminal event"):
        send(journal, request, handler)
    assert journal.history("trial")["first"]["state"] == "pending_or_unknown"


def test_dynamic_turn_and_followup(journal):
    def handler(request):
        body = json.loads(request.content)
        assert body["model"] == MODEL
        assert body["instructions"] == "Review one document"
        assert body["tools"] == [{"type": "computer"}]
        assert body["input"][0]["content"][0]["type"] == "input_file"
        assert body["text"]["format"]["schema"]["required"] == ["accepted"]
        return httpx2.Response(
            200,
            headers={"x-request-id": "req_1"},
            json={"id": "resp_1", "status": "completed", "output": []},
        )

    first = turn(
        "responses.create",
        model={"$var": "model"},
        input={"$var": "messages"},
        instructions={"$goal": True},
        tools=[{"type": "computer"}],
        prompt_cache_key="review",
        text={
            "format": {
                "type": "json_schema",
                "name": "approval",
                "strict": True,
                "schema": {
                    "type": "object",
                    "properties": {"accepted": {"type": "boolean"}},
                    "additionalProperties": False,
                    "required": ["accepted"],
                },
            }
        },
    )
    first.variables = {
        "model": MODEL,
        "messages": [{"role": "user", "content": [{"type": "input_file", "file_id": "file-1"}]}],
    }
    assert send(journal, first, handler)["receipt"]["request_id"] == "req_1"
    with pytest.raises(Refused, match="already attempted"):
        send(journal, first, handler)
    follow = turn(
        "responses.create",
        step="next",
        model=MODEL,
        input="next",
        previous_response_id={"$receipt": "first.id"},
    )
    assert follow.resolve(journal.history("trial"))["previous_response_id"] == "resp_1"
    with pytest.raises(Refused, match="different goal"):
        journal.history("trial", "new goal")
    assert not Journal(journal.db, "other-key").history("trial")
    assert "file-1" not in str(journal.history("trial"))


def test_subagents_use_beta_responses_and_approved_secrets(journal):
    env = {"MC_OPENAI_SECRET_DOCS": "private-credential", "MC_OPENAI_SECRET_DOCS_TARGET": URL}

    def handler(request):
        assert request.url.path == "/v1/responses"
        assert request.headers["openai-beta"] == MULTI_AGENT
        body = json.loads(request.content)
        assert body["multi_agent"]["enabled"]
        assert body["tools"][0]["authorization"] == "private-credential"
        return httpx2.Response(200, json={"id": "resp_2", "tools": body["tools"]})

    request = turn(
        "beta.responses.create",
        model="gpt-6.2-sol",
        input="review",
        betas=[MULTI_AGENT],
        multi_agent={"enabled": True, "max_concurrent_subagents": 2},
        tools=[
            {
                "type": "mcp",
                "server_url": URL,
                "server_label": "docs",
                "authorization": {"$secret": "DOCS"},
                "require_approval": "always",
            }
        ],
    )
    assert "private-credential" not in str(send(journal, request, handler, env))
    assert "private-credential" not in str(journal.history("trial"))
    request.args["tools"][0]["server_url"] = "https://other.example.org/"
    with pytest.raises(Refused, match="destination"):
        send(journal, request, handler, env)


def test_container_and_skill_bindings(journal):
    def handler(request):
        body = json.loads(request.content)
        assert body["network_policy"]["domain_secrets"][0]["value"] == "opaque"
        return httpx2.Response(200, json={"id": "cntr_1", "status": "running"})

    request = turn(
        "containers.create",
        name="test",
        memory_limit="1g",
        skills=[{"type": "skill_reference", "skill_id": "skill_1", "version": "2"}],
        network_policy={
            "type": "allowlist",
            "allowed_domains": ["example.org"],
            "domain_secrets": [
                {"name": "TOKEN", "domain": "example.org", "value": {"$secret": "TOKEN"}}
            ],
        },
    )
    send(
        journal,
        request,
        handler,
        {"MC_OPENAI_SECRET_TOKEN": "opaque", "MC_OPENAI_SECRET_TOKEN_TARGET": "example.org"},
    )
    assert request.args["network_policy"]["domain_secrets"][0]["value"] == {"$secret": "TOKEN"}

    def skill(request):
        assert b"SKILL.md" in request.content and b"hello" in request.content
        return httpx2.Response(200, json={"id": "skill_1"})

    send(
        journal,
        turn(
            "skills.create",
            step="upload",
            files=[{"filename": "review/SKILL.md", "base64": base64.b64encode(b"hello").decode()}],
        ),
        skill,
    )


def test_decision_json_and_images(journal):
    def handler(request):
        assert request.url.path == "/v1/decisions"
        assert json.loads(request.content)["input"][0]["content"][0]["data"]["version"] == 1
        return httpx2.Response(200, json={"answers": [{"type": "predicate", "probability": 0.8}]})

    decision = turn(
        "decisions.create",
        model=MODEL,
        questions=[{"type": "predicate", "instructions": "ok?"}],
        input=[
            {
                "role": "user",
                "content": [
                    {"type": "input_json", "data": {"version": 1}},
                    {"type": "input_image", "image_url": "https://example.org/photo.jpg"},
                ],
            }
        ],
    )
    assert send(journal, decision, handler)["result"]["answers"][0]["probability"] == 0.8


@pytest.mark.parametrize(
    ("call", "args"),
    [
        ("beta.agents.sessions.create", {}),
        ("admin.keys.list", {}),
        ("responses.create", {"extra_body": {"model": "override"}}),
        ("responses.create", {"model": MODEL, "tools": [{"type": "unknown"}]}),
        ("responses.create", {"model": MODEL, "conversation": "c", "previous_response_id": "r"}),
        ("decisions.create", {"model": MODEL, "input": "x", "questions": []}),
        (
            "decisions.create",
            {
                "model": MODEL,
                "input": "x",
                "questions": [{"type": "predicate", "instructions": "x"}],
                "tools": [],
            },
        ),
        (
            "batches.create",
            {"completion_window": "24h", "endpoint": "/v1/decisions", "input_file_id": "file"},
        ),
    ],
)
def test_refuse_unsupported(call, args):
    with pytest.raises(Refused):
        validate(call, args)


@pytest.mark.parametrize(
    "args",
    [
        {"input": {"$secret": "SECRET"}},
        {"input": {"$var": "missing"}},
        {"input": {"$receipt": "missing.id"}},
        {
            "tools": [
                {"type": "mcp", "server_label": "a", "server_url": URL, "authorization": "literal"}
            ]
        },
    ],
)
def test_no_effect_on_invalid_bindings(journal, args):
    with pytest.raises(Refused):
        send(journal, turn("responses.create", model=MODEL, **args), pytest.fail)
    assert not journal.history("trial")


def test_batch_upload_survives_uncertain_create(journal):
    calls = []

    def handler(request):
        calls.append(request.url.path)
        if request.url.path == "/v1/files":
            assert (
                b'"url":"/v1/responses"' in request.content
                and b'"custom_id":"doc"' in request.content
            )
            return httpx2.Response(200, json={"id": "file-123"})
        assert json.loads(request.content)["input_file_id"] == "file-123"
        raise httpx2.ReadTimeout("private")

    submission = turn(
        "batches.submit",
        endpoint="/v1/responses",
        requests=[{"custom_id": "doc", "body": {"model": MODEL, "input": "hello"}}],
    )
    with pytest.raises(Refused, match="unknown"):
        send(journal, submission, handler)
    with pytest.raises(Refused, match="already attempted"):
        send(journal, submission, handler)
    assert calls == ["/v1/files", "/v1/batches"]
    assert journal.history("trial")["first"]["input_file_id"] == "file-123"


@pytest.mark.parametrize(
    "second",
    [
        {"custom_id": "one", "body": {"model": MODEL}},
        {"custom_id": "two", "body": {"model": "other"}},
        {"custom_id": "two", "body": {"model": MODEL, "stream": True}},
        {"custom_id": "two", "body": {"model": MODEL, "input": "a", "extra_headers": {}}},
        {
            "custom_id": "two",
            "body": {
                "model": MODEL,
                "tools": [
                    {
                        "type": "mcp",
                        "server_url": URL,
                        "server_label": "a",
                        "authorization": "private",
                    }
                ],
            },
        },
    ],
)
def test_invalid_batch_never_uploads(journal, second):
    submission = turn(
        "batches.submit",
        endpoint="/v1/responses",
        requests=[{"custom_id": "one", "body": {"model": MODEL, "input": "hello"}}, second],
    )
    with pytest.raises(Refused):
        send(journal, submission, pytest.fail)
    assert not journal.history("trial")


def test_batch_image_references():
    data = prepare(
        {
            "endpoint": "/v1/images/edits",
            "requests": [
                {
                    "custom_id": "edit",
                    "body": {
                        "images": [{"file_id": "file-1"}],
                        "prompt": "brighten",
                        "model": "gpt-image-2",
                    },
                }
            ],
        }
    )
    assert json.loads(data)["body"]["images"] == [{"file_id": "file-1"}]


@pytest.mark.parametrize(
    ("endpoint", "body"),
    [
        ("/v1/chat/completions", {"model": MODEL, "messages": [{"role": "user", "content": "hi"}]}),
        ("/v1/completions", {"model": "davinci-002", "prompt": "hello"}),
        ("/v1/moderations", {"model": "omni-moderation-latest", "input": "hello"}),
        ("/v1/embeddings", {"model": "text-embedding-3-small", "input": ["one", "two"]}),
        ("/v1/images/generations", {"model": "gpt-image-2", "prompt": "lake"}),
    ],
)
def test_other_batch_endpoints(endpoint, body):
    data = prepare({"endpoint": endpoint, "requests": [{"custom_id": "first", "body": body}]})
    assert json.loads(data)["body"] == body


def test_variable_document_overrides_saved_turn(tmp_path):
    from argparse import Namespace

    from mc_openai.__main__ import _turn

    variables = tmp_path / "variables.json"
    variables.write_text('{"document":"Today"}', encoding="utf-8")
    request = _turn(
        Namespace(
            file=EXAMPLES / "respond.json",
            variables=variables,
            step="revised",
        )
    )
    assert request.step == "revised"
    assert request.resolve({})["input"] == "Today"


def test_preview_does_not_spend_or_reserve(journal):
    request = Turn.model_validate(discover()["example"])
    result = execute(request, journal, Bindings({}, False), None, pytest.fail)
    assert result["state"] == "validated"
    assert not journal.history(request.session)


def test_focused_schema_is_self_contained():
    from jsonschema import Draft202012Validator

    shape = discover("responses.create", "tools.shell")["schema"]
    assert "ContainerAutoParam" in shape["$defs"]
    assert "Mcp" not in shape["$defs"]
    Draft202012Validator(shape).validate(
        {"type": "shell", "environment": {"type": "container_auto"}}
    )
    assert "goal" in discover("turn")["schema"]["required"]


def test_download_unordered_batch_results(journal):
    def handler(request):
        assert request.url.path == "/v1/files/file-1/content"
        rows = [
            {"custom_id": "b", "error": {"message": "refused"}},
            {"custom_id": "a", "response": {}},
        ]
        return httpx2.Response(200, content="\n".join(map(json.dumps, rows)).encode())

    reply = send(journal, turn("batches.results", file_id="file-1"), handler)
    assert reply["result"]["rows"]["b"]["error"]["message"] == "refused"


def test_refused_provider_does_not_leak_error_body(journal):
    def handler(request):
        return httpx2.Response(
            400, headers={"x-request-id": "req_rejected"}, json={"error": {"message": "sensitive"}}
        )

    with pytest.raises(Refused, match="HTTP 400") as error:
        send(journal, turn("responses.create", model=MODEL, input="sensitive"), handler)
    assert "sensitive" not in str(error.value)
    assert journal.history("trial")["first"]["request_id"] == "req_rejected"
    assert journal.history("trial")["first"]["state"] == "rejected"
