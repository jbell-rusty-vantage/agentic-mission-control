"""Execute a single direct provider turn and report the provider's actual status."""

from __future__ import annotations

import base64
from collections.abc import Callable
from copy import deepcopy
from typing import Any

import openai

from . import Payload, batch
from .catalog import Refused, method, validate
from .inputs import Bindings, uploads
from .session import RECEIPT_IDS, Journal, Turn


def _serialize(result: Any) -> Any:
    if hasattr(result, "model_dump"):
        return result.model_dump(mode="json", exclude_unset=True, by_alias=True)
    if hasattr(result, "read"):
        return {"base64": base64.b64encode(result.read()).decode("ascii")}
    return result


def _receipt(result: Payload, request_id: str | None) -> Payload:
    receipt = {"state": "received", "request_id": request_id}
    if not isinstance(result, dict):
        return receipt
    for name in RECEIPT_IDS | {"status", "model", "usage", "request_counts"}:
        if result.get(name) is not None:
            receipt[name] = result[name]
    for item in result.get("output") or []:
        container = item.get("container_id") or (item.get("environment") or {}).get("container_id")
        if container:
            receipt["container_id"] = container
    return receipt


def _read(
    result: Any, emit: Callable[[Payload], None], checkpoint: Payload
) -> tuple[object, str | None]:
    if not isinstance(result, openai.Stream):
        return _serialize(result), getattr(result, "_request_id", None)
    checkpoint["request_id"] = result.response.headers.get("x-request-id")
    terminal = None
    with result:
        for event in result:
            data = _serialize(event)
            if data.get("type") == "response.created":
                checkpoint["id"] = data["response"]["id"]
            emit(data)
            if data.get("type") in {"response.completed", "response.incomplete", "response.failed"}:
                terminal = data["response"]
            elif data.get("type") == "error":
                raise Refused("Provider stream returned an error.")
    return terminal or {"status": "stream_ended"}, checkpoint["request_id"]


def _dispatch(
    client: openai.OpenAI,
    call: str,
    args: Payload,
    emit: Callable[[Payload], None],
    checkpoint: Payload,
) -> tuple[Any, str | None]:
    if call == "batches.results":
        content = client.files.content(**args)
        return batch.results(content.read()), content.response.headers.get("x-request-id")
    result = method(client, call)(**args)
    output, request_id = _read(result, emit, checkpoint)
    if (
        call.startswith(("responses.", "beta.responses."))
        and isinstance(output, dict)
        and output.get("status") == "stream_ended"
    ):
        raise Refused("Response stream ended without a terminal event.")
    return output, request_id


def execute(
    turn: Turn,
    journal: Journal,
    bindings: Bindings,
    client: openai.OpenAI | None,
    emit: Callable[[Payload], None],
) -> Payload:
    """Validate locally, then reserve before the first effect. Never retry uncertain work."""
    args = deepcopy(turn.resolve(journal.history(turn.session, turn.goal)))
    bindings.bind(turn.call, args)
    payload = None
    if turn.call == "batches.submit":
        payload = batch.prepare(args)
    else:
        validate(turn.call, args)
        uploads(turn.call, args)
    if not bindings.send:
        return {
            "state": "validated",
            "call": turn.call,
            "sdk": openai.__version__,
            "batch_bytes": len(payload) if payload else None,
        }
    if client is None:
        raise Refused("Missing OpenAI client.")
    journal.reserve(turn)
    checkpoint: Payload = {"state": "pending_or_unknown", "sdk": openai.__version__}
    try:
        if payload:
            uploaded = client.files.create(file=("batch.jsonl", payload), purpose="batch")
            checkpoint["input_file_id"] = args["input_file_id"] = uploaded.id
            checkpoint["upload_request_id"] = getattr(uploaded, "_request_id", None)
            journal.save(turn, checkpoint)
        call = "batches.create" if payload else turn.call
        output, request_id = _dispatch(
            client, call, args, lambda event: emit(bindings.redact(event)), checkpoint
        )
        output = bindings.redact(output)
        checkpoint.update(_receipt(output or {}, request_id))
    except openai.APIStatusError as error:
        checkpoint.update(http_status=error.status_code, request_id=error.request_id)
        if 400 <= error.status_code < 500 and error.status_code != 408:
            checkpoint["state"] = "rejected"
        raise Refused(
            f"OpenAI HTTP {error.status_code}. Inspect history before retrying."
        ) from None
    except openai.OpenAIError as error:
        checkpoint["failure"] = type(error).__name__
        raise Refused("OpenAI outcome unknown. Inspect history before retrying.") from None
    finally:
        journal.save(turn, checkpoint)
    return {"receipt": checkpoint, "result": output}
