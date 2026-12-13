"""Prepare endpoint-specific Batch JSONL locally before the first upload."""

from __future__ import annotations

import json
from copy import deepcopy
from functools import cache

from jsonschema import Draft202012Validator

from . import Payload
from .catalog import BATCH_ENDPOINTS, Refused, schema, validate


def results(content: bytes) -> Payload:
    """Preserve per-row errors and join by custom_id regardless of completion order."""
    rows = {}
    for line in content.splitlines():
        row = json.loads(line)
        key = row.get("custom_id")
        if not key or key in rows:
            raise Refused("Batch result has missing or duplicate custom_id.")
        rows[key] = row
    return {"rows": rows}


@cache
def image_edit_schema() -> Payload:
    """Batch uses JSON image references where the synchronous SDK uses multipart files."""
    result = deepcopy(schema("images.edit"))
    props = result["properties"]
    del props["image"]
    reference = {
        "type": "object",
        "minProperties": 1,
        "maxProperties": 1,
        "additionalProperties": False,
        "properties": {key: {"type": "string", "minLength": 1} for key in ("file_id", "image_url")},
    }
    props.update(
        images={"type": "array", "minItems": 1, "items": reference},
        mask=reference,
        markup=reference,
    )
    result["required"].remove("image")
    result["required"].append("images")
    return result


def _validate_row(call: str, body: Payload) -> None:
    if body.get("stream") or body.get("background"):
        raise Refused("Batch requests cannot stream or run in background mode.")
    if call == "images.edit":
        if not Draft202012Validator(image_edit_schema()).is_valid(body):
            raise Refused("Batch image edits need images with file_id or image_url.")
    else:
        validate(call, body)
    for tool in body.get("tools") or []:
        if tool.get("type") == "mcp" and (tool.get("authorization") or tool.get("headers")):
            raise Refused("Batch files cannot carry MCP credentials.")
        policy = (tool.get("environment") or {}).get("network_policy") or {}
        if policy.get("domain_secrets"):
            raise Refused("Use an existing container reference for domain secrets.")
    if body.get("model") == "omni-moderation-csam-latest":
        raise Refused("This moderation model is synchronous only.")


def prepare(args: Payload) -> bytes:
    """Build a bounded, single-model file. Preserve operator custom IDs for joining outputs."""
    args.setdefault("completion_window", "24h")
    validate("batches.submit", args)
    endpoint = args["endpoint"]
    rows = args.pop("requests")
    seen = set()
    model = rows[0]["body"].get("model")
    data = bytearray()
    embeddings = 0
    for index, row in enumerate(rows, 1):
        if row["custom_id"] in seen or row.get("url", endpoint) != endpoint:
            raise Refused(f"Batch row {index} has a duplicate custom_id or mismatched URL.")
        seen.add(row["custom_id"])
        body = row["body"]
        if model != body.get("model"):
            raise Refused("All batch rows must use the same model.")
        try:
            _validate_row(BATCH_ENDPOINTS[endpoint], body)
        except Refused as error:
            raise Refused(f"Batch row {index}: {error}") from None
        if endpoint == "/v1/embeddings":
            inputs = body["input"]
            many = isinstance(inputs, list) and inputs and not isinstance(inputs[0], int)
            embeddings += len(inputs) if many else 1
            if embeddings > 50000:
                raise Refused("Batch exceeds 50,000 embedding inputs.")
        line = dict(row, method="POST", url=endpoint)
        data.extend(json.dumps(line, ensure_ascii=False, separators=(",", ":")).encode() + b"\n")
        if len(data) > 200_000_000:
            raise Refused("Batch exceeds 200 MB.")
    return bytes(data)
