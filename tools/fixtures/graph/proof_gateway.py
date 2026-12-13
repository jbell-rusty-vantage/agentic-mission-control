"""Loopback-only, text-only model gateway for disposable paid proofs.

The tenant store resolves a ledger-specific alias. The caller cannot set a destination, add
headers, opt into chargeable hosted tools or raise the output ceiling. The original
response bytes are returned, including streaming tool calls and usage.
"""

import argparse
import hashlib
import hmac
import json
from pathlib import Path

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from tools.dev.planes import read_env_file
from tools.fixtures.graph.proof_budget import PRICES, LimitReached, reserve, settle, summary

HOSTS = {"openai": "https://api.openai.com/v1", "anthropic": "https://api.anthropic.com/v1"}


def alias(ledger: Path, provider: str, credential: str) -> str:
    """Derive a high-entropy token valid only at this gateway for this proof."""
    scope = f"mission-control/paid-proof/v1/{ledger.resolve().as_uri()}/{provider}"
    return "proof-" + hmac.digest(credential.encode(), scope.encode(), "sha256").hex()


def provider_keys(source: Path) -> dict[str, str]:
    env = read_env_file(source / ".env")
    keys = {provider: env[provider.upper() + "_API_KEY"] for provider in HOSTS}
    if any(len(credential) < 24 for credential in keys.values()):
        raise ValueError("Missing provider credential")
    return keys


def prepare(provider: str, operation: str, data: dict) -> dict:
    price = PRICES.get(data.get("model"))
    if not price or price.provider != provider:
        raise ValueError("Unquoted model")
    if not price.output_nano:
        items = data.get("input")
        if isinstance(items, str):
            items = [items]
        if (
            operation != "embeddings"
            or not isinstance(items, list)
            or not 1 <= len(items) <= 32
            or not all(isinstance(item, str) and item for item in items)
            or set(data) - {"input", "model", "encoding_format", "dimensions"}
        ):
            raise ValueError("Expected a small text batch")
        return data
    if operation != "chat/completions" or set(data) - {
        "model",
        "messages",
        "stream",
        "stream_options",
        "n",
        "temperature",
        "top_p",
        "stop",
        "tools",
        "tool_choice",
        "parallel_tool_calls",
        "max_tokens",
        "max_completion_tokens",
    }:
        raise ValueError("Unsupported request")
    if data.get("n", 1) != 1 or any(t.get("type") != "function" for t in data.get("tools", [])):
        raise ValueError("Expected one text response with local functions only")
    for message in data["messages"]:
        if set(message) - {"content", "role", "name", "tool_calls", "tool_call_id", "refusal"}:
            raise ValueError("Unsupported message fields")
        content = message.get("content")
        if isinstance(content, list):
            if any(c.get("type") != "text" or set(c) != {"type", "text"} for c in content):
                raise ValueError("Expected plain text")
        elif content is not None and not isinstance(content, str):
            raise ValueError("Expected text")
    output = min(4096, data.pop("max_tokens", 4096), data.pop("max_completion_tokens", 4096))
    data["max_tokens" if provider == "anthropic" else "max_completion_tokens"] = output
    if data.get("stream"):
        data["stream_options"] = {"include_usage": True}
    else:
        data.pop("stream_options", None)
    return data


def metered(raw: bytes, stream: bool) -> dict:
    if not stream:
        return json.loads(raw)
    usage = []
    done = False
    for line in raw.splitlines():
        if line.startswith(b"data:"):
            part = line[5:].strip()
            if part == b"[DONE]":
                done = True
                continue
            chunk = json.loads(part)
            if chunk.get("usage") is not None:
                usage.append(chunk)
    if not done or len(usage) != 1:
        raise ValueError("No unique final usage")
    return usage[0]


def create_app(ledger: Path, credentials: dict[str, str], transport=None):
    summary(ledger)
    expected = {
        provider: ("Bearer " + alias(ledger, provider, key)).encode()
        for provider, key in credentials.items()
        if provider in HOSTS
    }

    async def invoke(req: Request):
        provider, operation = req.path_params["provider"], req.path_params["operation"]
        bearer = req.headers.get("authorization", "")
        if provider not in expected or not hmac.compare_digest(bearer.encode(), expected[provider]):
            return JSONResponse({"error": "wrong proof alias"}, 403)
        try:
            raw = await req.body()
            if len(raw) > 240_000:
                raise ValueError("Too large")
            data = prepare(provider, operation, json.loads(raw))
            payload = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
        except (ValueError, KeyError, TypeError, AttributeError):
            return JSONResponse({"error": "outside proof limits"}, 400)
        try:
            key = reserve(ledger, data["model"], hashlib.sha256(payload).hexdigest())
        except LimitReached:
            return JSONResponse({"error": "proof spending limit"}, 402)
        try:
            async with httpx.AsyncClient(
                transport=transport, timeout=150, trust_env=False, follow_redirects=False
            ) as client:
                reply = await client.post(
                    HOSTS[provider] + "/" + operation,
                    content=payload,
                    headers={
                        "Authorization": "Bearer " + credentials[provider],
                        "Content-Type": "application/json",
                    },
                )
            if not reply.is_success:
                return JSONResponse(
                    {"error": "vendor refusal, reservation kept"}, reply.status_code
                )
            settle(ledger, key, metered(reply.content, bool(data.get("stream"))))
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            return JSONResponse({"error": "unverified response, reservation kept"}, 502)
        return Response(reply.content, media_type=reply.headers.get("content-type"))

    return Starlette(routes=[Route("/{provider}/v1/{operation:path}", invoke, methods=["POST"])])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ledger", type=Path)
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("--source", type=Path, required=True)
    args = parser.parse_args()
    uvicorn.run(
        create_app(args.ledger, provider_keys(args.source)),
        host="127.0.0.1",
        port=args.port,
        access_log=False,
    )
