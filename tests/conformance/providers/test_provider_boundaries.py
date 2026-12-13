import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from tests.conformance.providers.test_scripted_submission import case

from mission_control.adapters.providers.deep_agents import materializer
from mission_control.adapters.providers.deep_agents import model_factory as model_factory_module
from mission_control.adapters.providers.deep_agents.kernel import command_boundary
from mission_control.adapters.providers.deep_agents.kernel.command_boundary import (
    CommandBoundaryMiddleware,
)
from mission_control.adapters.providers.deep_agents.model_factory import ModelSettings
from mission_control.adapters.providers.deep_agents.run_context import CURRENT_RUN
from mission_control.application.ports.provider_port import BoundaryState, ProviderRefused


@pytest.mark.parametrize("state", ["paused", "gone"])
def test_boundary_requests_paused(state, monkeypatch):
    monkeypatch.setattr(command_boundary, "get_config", lambda: {"metadata": {"langgraph_step": 3}})
    control = Mock()
    run = SimpleNamespace(
        ctx=SimpleNamespace(
            mailbox=SimpleNamespace(at_boundary=AsyncMock(return_value=BoundaryState(state, ())))
        ),
        control=control,
        delivery_checked=True,
    )
    token = CURRENT_RUN.set(run)
    try:
        asyncio.run(CommandBoundaryMiddleware().abefore_model({}, None))
        run.ctx.mailbox.at_boundary.assert_awaited_once_with("before_model:3", [])
        control.request_drain.assert_called_once_with("paused")
    finally:
        CURRENT_RUN.reset(token)


def test_missing_named_kernel_is_refused(monkeypatch):
    class AlternateBudget(materializer.BudgetMiddleware):
        pass

    sample = case([{"text": "ok"}])
    monkeypatch.setattr(materializer, "BudgetMiddleware", AlternateBudget)
    with pytest.raises(ProviderRefused) as failure:
        asyncio.run(sample.adapter.materialize(sample.cfg, sample.comp, None, sample.unit, 1))
    assert (failure.value.code, failure.value.reason) == ("PROVIDER_DRIFT", "stack")


def test_vendor_pools_closed(monkeypatch):
    from mission_control.adapters.providers.deep_agents.model_factory import model_factory

    monkeypatch.setattr(model_factory_module, "SETTINGS", ModelSettings())
    sample = case([{"text": "ok"}])
    body = {"kind": "vendor", "vendor": "openai", "model": "offline", "key": "model_key"}
    cache = sample.adapter._vendor_models
    model = model_factory(
        body, "scan", False, vendor_models=cache, keys={"model_key": "offline-test-key"}
    )
    assert (
        model_factory(
            body, "scan", False, vendor_models=cache, keys={"model_key": "offline-test-key"}
        )
        is model
    )
    with pytest.raises(ProviderRefused) as missing:
        model_factory({**body, "api": "responses"}, "scan", False, vendor_models=cache)
    assert missing.value.code == "SECRET_UNAVAILABLE"
    responses = model_factory(
        {**body, "api": "responses"},
        "scan",
        False,
        vendor_models=cache,
        keys={"model_key": "offline-test-key"},
    )
    assert responses is not model and responses.use_responses_api and responses.store is False
    asyncio.run(sample.adapter.aclose())
    assert model.http_client.is_closed and model.http_async_client.is_closed and not cache


def test_repeated_last_tool_hold(tmp_path, monkeypatch):
    from mission_control.adapters.providers.deep_agents.model_factory import model_factory
    from mission_control.adapters.providers.deep_agents.script_hold import ScriptHoldMiddleware

    monkeypatch.setattr(model_factory_module, "SETTINGS", ModelSettings(hold_dir=str(tmp_path)))
    reply = {
        "tool_calls": [{"name": "ls", "args": {}}],
        "hold": {"at": "before_tool", "name": "held", "tool": "ls"},
    }
    model = model_factory(
        {
            "kind": "scripted",
            "scripts": {"scan": {"replies": [reply], "when_exhausted": "repeat_last"}},
        },
        "scan",
        False,
    )
    (tmp_path / "held.release").touch()
    handler = AsyncMock(return_value="ok")
    request = SimpleNamespace(tool_call={"id": "call_5_0", "name": "ls"})
    answer = asyncio.run(ScriptHoldMiddleware(model).awrap_tool_call(request, handler))
    assert answer == "ok" and (tmp_path / "held.reached").is_file()
    handler.assert_awaited_once_with(request)


def test_work_startup_rejects_factory_that_permits_scripted_in_production(monkeypatch):
    from mission_control.adapters.providers.deep_agents import model_factory
    from mission_control.adapters.providers.deep_agents.scripted_model import SELF_TEST_BODY

    faulty_factory = Mock(return_value=object())
    monkeypatch.setattr(model_factory, "model_factory", faulty_factory)
    with pytest.raises(ProviderRefused) as refused:
        model_factory.scripted_model_check(True)
    faulty_factory.assert_called_once_with(SELF_TEST_BODY, "default", True)
    assert refused.value.code == "SCRIPTED_MODEL_REFUSED"


@pytest.mark.asyncio
@pytest.mark.parametrize("reverse", [False, True])
async def test_sealed_vendors_are_distinct_and_ignore_ambient_headers(monkeypatch, reverse):
    import httpx

    monkeypatch.setenv("ANTHROPIC_CUSTOM_HEADERS", "X-Ambient: marker")
    monkeypatch.setattr(
        model_factory_module,
        "SETTINGS",
        ModelSettings(),
    )
    cache = {}
    bodies = [
        {"kind": "vendor", "vendor": "anthropic", "model": "m", "key": "model_key"},
        {"kind": "vendor", "vendor": "openai", "model": "anthropic|m", "key": "model_key"},
    ]
    sample = case([])
    sample.adapter._vendor_models = cache
    models = {
        body["vendor"]: model_factory_module.model_factory(
            body, "scan", True, vendor_models=cache, keys={"model_key": "offline-test-key"}
        )
        for body in (reversed(bodies) if reverse else bodies)
    }
    assert isinstance(models["anthropic"], model_factory_module.AnthropicModel)
    assert isinstance(models["openai"], model_factory_module.VendorModel)
    requests = []

    def reply(transport, request):
        requests.append(request)
        return httpx.Response(200, json={"data": [], "has_more": False})

    async def async_reply(transport, request):
        return reply(transport, request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", reply)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", async_reply)
    try:
        models["anthropic"]._client.models.list()
        await models["anthropic"]._async_client.models.list()
        assert len(requests) == 2
        assert all(
            "X-Ambient" not in req.headers and req.headers["x-api-key"] == "offline-test-key"
            for req in requests
        )
    finally:
        await sample.adapter.aclose()
