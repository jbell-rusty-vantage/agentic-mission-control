"""Defect: parallel reservations or ambiguous replies permit duplicate spend."""

import json
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from tools.fixtures.graph.proof_budget import LimitReached, initialize, reserve, settle, summary
from tools.fixtures.graph.proof_gateway import alias, create_app
from tools.fixtures.graph.proof_reconcile import price, watermark

KEYS = {"openai": "sk-unit-test", "anthropic": "sk-ant-unit-test"}

MODEL = "gpt-4.1-mini-2025-04-14"
BODY = {"model": MODEL, "messages": [{"role": "user", "content": "test-message"}]}
USAGE = {"model": MODEL, "usage": {"prompt_tokens": 20, "completion_tokens": 5, "total_tokens": 25}}


def test_concurrent_reservations_survive_reopen(tmp_path):
    ledger = tmp_path / "budget"
    initialize(ledger, 3)

    def admit(i):
        try:
            return reserve(ledger, MODEL, str(i))
        except LimitReached:
            return None

    with ThreadPoolExecutor(max_workers=16) as pool:
        admitted = [value for value in pool.map(admit, range(40)) if value]
    assert len(set(admitted)) == len(admitted) == 5
    assert summary(ledger)["available"] == 0
    with pytest.raises(FileExistsError):
        initialize(ledger, 30)
    with pytest.raises(ValueError, match="Unverifiable"):
        settle(ledger, admitted[0], {**USAGE, "usage": {"prompt_tokens": -1}})
    assert summary(ledger)["available"] == 0
    settle(ledger, admitted[0], USAGE)
    with pytest.raises(ValueError, match="already settled"):
        settle(ledger, admitted[0], USAGE)
    assert summary(ledger)["available"] == 600_000_000 - 16_000
    assert admit(40) is None


@pytest.mark.parametrize("stream", [False, True])
async def test_paid_gateway_forwards_only_fixed_endpoint_and_verified_usage(tmp_path, stream):
    ledger = tmp_path / "budget"
    initialize(ledger, 1)
    raw = json.dumps(USAGE).encode()
    if stream:
        raw = b'data: {"choices":[]}\n\ndata: ' + raw + b"\n\ndata: [DONE]\n\n"

    def exchange(request):
        assert str(request.url) == "https://api.openai.com/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer sk-unit-test"
        assert json.loads(request.content)["max_completion_tokens"] == 4096
        return httpx.Response(200, content=raw)

    app = create_app(ledger, KEYS, httpx.MockTransport(exchange))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://127.0.0.1",
        headers={"Authorization": "Bearer " + alias(ledger, "openai", KEYS["openai"])},
    ) as client:
        path = "/openai/v1/chat/completions"
        for invalid in [
            {"service_tier": "priority"},
            {"model": "latest"},
            {"n": 2},
            {"tools": [{"type": "web_search"}]},
            {"messages": [{"content": [{"type": "image_url"}]}]},
        ]:
            assert (await client.post(path, json={**BODY, **invalid})).status_code == 400
        assert (await client.post("/anthropic/v1/chat/completions", json=BODY)).status_code == 403
        for token in [KEYS["openai"], alias(tmp_path / "other", "openai", KEYS["openai"])]:
            assert (
                await client.post(path, json=BODY, headers={"Authorization": "Bearer " + token})
            ).status_code == 403
        assert summary(ledger)["usage"] == []
        result = await client.post(path, json={**BODY, "stream": stream, "max_tokens": 9000})
        assert result.content == raw
        assert summary(ledger)["available"] == 1_000_000_000 - 16_000
    assert b"test-message" not in ledger.read_bytes()
    assert b"sk-unit-test" not in ledger.read_bytes()


async def test_lost_reply_keeps_the_ceiling_even_on_restart(tmp_path):
    ledger = tmp_path / "budget"
    initialize(ledger, 1)
    dispatched = []

    def exchange(request):
        dispatched.append(request.url)
        raise httpx.ReadTimeout("missing reply")

    for expected in (502, 402):
        app = create_app(ledger, KEYS, httpx.MockTransport(exchange))
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1",
            headers={"Authorization": "Bearer " + alias(ledger, "openai", KEYS["openai"])},
        ) as client:
            reply = await client.post("/openai/v1/chat/completions", json=BODY)
            assert reply.status_code == expected
    assert len(dispatched) == 1
    assert summary(ledger)["usage"][0]["pending"] == 600_000_000


def test_reconciliation_counts_duplicates_and_unresolved_calls(tmp_path):
    ledger = tmp_path / "budget"
    initialize(ledger, 3)
    entries = []

    def read(op, request):
        assert request["run_id"] == "example"
        if op == "run_show":
            return {"run_id": "example", "position": 7, "ended_at": "then"}
        assert op == "run_entries"
        return {"entries": entries, "next": None}

    def statement():
        return price(read, "example", ledger, 0, watermark(ledger))

    for i in range(2):
        key = reserve(ledger, MODEL, "digest")
        entries.append(
            {
                "address": f"model-{i}",
                "position": i + 1,
                "kind": "model_call",
                "state": "closed",
                "facts": {
                    "response_model": MODEL,
                    "usage_observed": True,
                    "input_tokens": 20,
                    "output_tokens": 5,
                },
            }
        )
        assert not statement()["whole_run_priced_from_record"]
        settle(ledger, key, USAGE)
        assert statement()["whole_run_priced_from_record"]
    assert statement()["recorded_usd"] == "0.000032"
    entries[0]["facts"]["input_tokens"] += 1
    entries[1]["facts"]["input_tokens"] -= 1
    assert not statement()["whole_run_priced_from_record"]
    assert statement()["ledger"]["unmatched_calls"] == 2
    entries.pop()
    assert statement()["ledger"]["unmatched_requests"] == 2
