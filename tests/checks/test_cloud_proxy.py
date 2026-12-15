"""Defect: an SDK or MCP transport escapes the designated development proxy."""

from __future__ import annotations

import socket
import ssl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import certifi
import pytest

from mission_control.adapters.local.provider_proxy import MODEL_HOSTS, ProviderProxy
from mission_control.adapters.mcp.mcp_server_client import McpServerClient
from mission_control.bootstrap.process_settings import read_settings
from mission_control.domain.agents.remote_definitions import ProbeFailed


def test_proxy_is_explicit_and_cannot_route_to_unselected_origins():
    environment = {"HTTPS_PROXY": "http://127.0.0.1:8080", "MC_PRODUCTION": "false"}
    assert read_settings("api", environment).provider_proxy is None
    configured = {**environment, "MC_EGRESS_PROXY": "env", "SSL_CERT_FILE": certifi.where()}
    assert read_settings("scheduler", configured).provider_proxy is None
    proxy = read_settings("work", configured).provider_proxy
    assert (
        proxy is not None
        and proxy.tls.verify_mode == ssl.CERT_REQUIRED
        and proxy.tls.check_hostname
    )
    assert proxy.options("http://127.0.0.1:17000", MODEL_HOSTS) == {}
    assert proxy.options("https://api.openai.com/v1", MODEL_HOSTS)["follow_redirects"] is False
    assert environment["HTTPS_PROXY"] not in repr(proxy)
    for url in (
        "http://api.openai.com",
        "https://api.openai.com.invalid",
        "https://api.openai.com:444",
        "https://a@api.openai.com",
    ):
        with pytest.raises(ValueError, match="Unapproved"):
            proxy.options(url, MODEL_HOSTS)
    for changed in (
        {"MC_PRODUCTION": "true"},
        {"HTTPS_PROXY": ""},
        {"HTTPS_PROXY": "http://example@proxy"},
        {"SSL_CERT_FILE": "wrong.pem"},
        {"HTTPS_PROXY": "https://proxy/redirect"},
    ):
        with pytest.raises(ValueError, match="Invalid development proxy"):
            read_settings("api", {**configured, **changed})


@pytest.fixture
def local_proxy(monkeypatch):
    attempts = []

    class Refusal(BaseHTTPRequestHandler):
        def do_CONNECT(self):
            attempts.append((self.path, self.headers.get("Authorization")))
            self.send_error(403)

        def log_message(self, *args):
            pass

    original = socket.getaddrinfo

    def loopback_only(host, *args, **kwargs):
        if host not in ("127.0.0.1", b"127.0.0.1", "localhost", b"localhost"):
            raise AssertionError("An external DNS request escaped the test proxy")
        return original(host, *args, **kwargs)

    with ThreadingHTTPServer(("127.0.0.1", 0), Refusal) as server:
        monkeypatch.setattr(socket, "getaddrinfo", loopback_only)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield (
                ProviderProxy.from_environment(
                    {
                        "MC_PRODUCTION": "false",
                        "HTTPS_PROXY": f"http://127.0.0.1:{server.server_port}",
                    }
                ),
                attempts,
            )
        finally:
            server.shutdown()
            thread.join(timeout=2)


@pytest.mark.parametrize(
    ("vendor", "host"), [("openai", "api.openai.com"), ("anthropic", "api.anthropic.com")]
)
async def test_sdk_uses_only_selected_proxy(local_proxy, monkeypatch, vendor, host):
    import anthropic
    import openai

    from mission_control.adapters.providers.deep_agents import model_factory as factory

    proxy, attempts = local_proxy
    monkeypatch.setattr(factory, "SETTINGS", factory.ModelSettings(proxy=proxy))
    model = factory.model_factory(
        {"kind": "vendor", "vendor": vendor, "model": "test", "key": "model_key"},
        "scan",
        False,
        keys={"model_key": "synthetic"},
    )
    if vendor == "openai":
        sync, async_client = model.root_client, model.root_async_client
    else:
        sync, async_client = model._client, model._async_client
    try:
        assert not sync._client.trust_env and not async_client._client.trust_env
        with pytest.raises((openai.APIConnectionError, anthropic.APIConnectionError)):
            sync.models.list()
        with pytest.raises((openai.APIConnectionError, anthropic.APIConnectionError)):
            await async_client.models.list()
        assert attempts == [(f"{host}:443", None)] * 2
    finally:
        sync.close()
        await async_client.close()


async def test_mcp_uses_only_selected_proxy(local_proxy):
    proxy, attempts = local_proxy
    adapter = McpServerClient(production=False, proxy=proxy)
    with pytest.raises(ProbeFailed):
        await adapter.served("tenant", "https://mcp.tavily.com/mcp", {})
    assert attempts and set(attempts) == {("mcp.tavily.com:443", None)}
