"""Resolve the sealed model body at materialization.

A `vendor` or `gateway` model names its key, a secret of the tenant's store, which the session
activity resolved once and hands here in `keys` (10, 7.10; R-10-43). No key is read from the
process's environment (R-10-83).
"""

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import httpx
from langchain_anthropic import ChatAnthropic
from langchain_core.language_models.base import LangSmithParams
from langchain_openai import ChatOpenAI
from openai import AsyncOpenAI, OpenAI
from pydantic import SecretStr, ValidationError

from mission_control.adapters.local.provider_proxy import MODEL_HOSTS, ProviderProxy
from mission_control.application.ports.provider_port import ProviderRefused
from mission_control.domain.engine.canonical_json import encode_value
from mission_control.domain.json_value import JsonValue

from .scripted_model import SELF_TEST_BODY, ModelBody, ScriptedChatModel


@dataclass(frozen=True)
class ModelSettings:
    """What the factory needs of the process's settings, read in `bootstrap/` (02, 7.2) and given
    once at start-up by `configure`: the folder of the scripted holds. Never a key."""

    hold_dir: str | None = None
    proxy: ProviderProxy | None = None


SETTINGS = ModelSettings()


def configure(settings: ModelSettings) -> None:
    """Called by the work process when it starts (and by a test that drives the factory alone)."""
    global SETTINGS
    SETTINGS = settings


class VendorModel(ChatOpenAI):
    def _get_ls_params(self, stop: list[str] | None = None, **kwargs: Any) -> LangSmithParams:
        return {**super()._get_ls_params(stop=stop, **kwargs), "ls_provider": "mission_control"}


class AnthropicModel(ChatAnthropic):
    def _get_ls_params(self, stop: list[str] | None = None, **kwargs: Any) -> LangSmithParams:
        return {**super()._get_ls_params(stop=stop, **kwargs), "ls_provider": "mission_control"}


ConfiguredModel = VendorModel | AnthropicModel
ModelCache = dict[tuple[str, str | None, str, str], ConfiguredModel]


def _key_of(body: Mapping[str, JsonValue], keys: Mapping[str, str]) -> tuple[str, str]:
    """The model's key and a digest of it for the cache, from `keys` alone."""
    name = body.get("key")
    if not isinstance(name, str):
        raise ProviderRefused("SECRET_UNAVAILABLE", "unknown")
    value = keys.get(name)
    if not value:
        raise ProviderRefused("SECRET_UNAVAILABLE", "unknown")
    return value, hashlib.sha256(value.encode("utf-8")).hexdigest()


def _vendor_model(name: str, key: str, gateway: str | None = None) -> VendorModel:
    # Build both transports explicitly: SDK and LangChain defaults otherwise consult
    # environment-selected proxies, organizations, gateway headers and base URLs.
    host = gateway or "https://api.openai.com/v1"
    options = SETTINGS.proxy.options(host, MODEL_HOSTS) if SETTINGS.proxy else {}
    sync_transport = httpx.Client(trust_env=False, **options)
    async_transport = httpx.AsyncClient(trust_env=False, **options)
    sync = OpenAI(
        api_key=key,
        base_url=host,
        max_retries=0,
        http_client=sync_transport,
        organization="",
        project="",
        admin_api_key="",
        webhook_secret="",
    )
    asynchronous = AsyncOpenAI(
        api_key=key,
        base_url=host,
        max_retries=0,
        http_client=async_transport,
        organization="",
        project="",
        admin_api_key="",
        webhook_secret="",
    )
    for client in (sync, asynchronous):
        client.organization = client.project = client.admin_api_key = client.webhook_secret = None
        client._custom_headers = {}
    model = VendorModel(
        model=name,
        base_url=host,
        api_key=SecretStr(key),
        openai_proxy="",
        max_retries=0,
        stream_usage=True,
        use_responses_api=False,
        http_client=sync_transport,
        http_async_client=async_transport,
        client=sync.chat.completions,
        async_client=asynchronous.chat.completions,
        root_client=sync,
        root_async_client=asynchronous,
        http_socket_options=(),
        stream_chunk_timeout=120.0,
    )
    model.openai_organization = None
    model._langsmith_gateway_headers = {}
    return model


def model_factory(
    body: Mapping[str, JsonValue],
    stage: str,
    production: bool,
    *,
    vendor_models: ModelCache | None = None,
    keys: Mapping[str, str] | None = None,
) -> ConfiguredModel | ScriptedChatModel:
    kind = body.get("kind")
    if ":" in str(body.get("model_name", body.get("model", ""))):
        raise ProviderRefused("PROVIDER_DRIFT", "model_name")
    if kind == "vendor" and body.get("vendor") == "anthropic":
        name = body.get("model")
        if not isinstance(name, str):
            raise ProviderRefused("SCRIPT_INVALID", "model")
        key, digest = _key_of(body, keys or {})
        cache_key: tuple[str, str | None, str, str] = ("anthropic", None, name, digest)
        if vendor_models is not None and cache_key in vendor_models:
            return vendor_models[cache_key]
        host = "https://api.anthropic.com"
        options = SETTINGS.proxy.options(host, MODEL_HOSTS) if SETTINGS.proxy else {}
        anthropic = AnthropicModel(
            model=name,
            api_key=SecretStr(key),
            base_url=host,
            max_retries=0,
            http_client=httpx.Client(trust_env=False, **options),
            http_async_client=httpx.AsyncClient(trust_env=False, **options),
        )
        # The pinned SDK merges ANTHROPIC_CUSTOM_HEADERS even with explicit transports.
        for client in (anthropic._client, anthropic._async_client):
            client._custom_headers = {}
        if vendor_models is not None:
            vendor_models[cache_key] = anthropic
        return anthropic
    if kind == "gateway" or (kind == "vendor" and body.get("vendor") == "openai"):
        gateway = body.get("base_url") if kind == "gateway" else None
        if kind == "gateway" and (not isinstance(gateway, str) or not gateway):
            raise ProviderRefused("SCRIPT_INVALID", "base_url")
        endpoint = gateway if isinstance(gateway, str) else None
        name = body.get("model")
        if not isinstance(name, str):
            raise ProviderRefused("SCRIPT_INVALID", "model")
        responses = kind == "vendor" and body.get("api") == "responses"
        route = "gateway" if endpoint else "openai"
        key, digest = _key_of(body, keys or {})
        cache_key = ("openai.responses" if responses else route, endpoint, name, digest)
        if vendor_models is not None and cache_key in vendor_models:
            return vendor_models[cache_key]
        model = _vendor_model(name, key, endpoint)
        if responses:
            model.use_responses_api = True
            model.store = False
        if vendor_models is not None:
            vendor_models[cache_key] = model
        return model
    if kind != "scripted":
        raise ProviderRefused("MODEL_KIND_NOT_BUILT", str(kind))
    if production:
        raise ProviderRefused("SCRIPTED_MODEL_REFUSED")
    try:
        parsed = ModelBody.model_validate(encode_value(body))
    except ValidationError as error:
        location = error.errors()[0]["loc"]
        reason = "hold" if "hold" in location else str(location[-1])
        raise ProviderRefused("SCRIPT_INVALID", reason) from error
    for candidate in parsed.scripts.values():
        for reply in candidate.replies:
            if reply.hold and (
                not SETTINGS.hold_dir
                or ((reply.hold.at in {"before_tool", "after_tool"}) != bool(reply.hold.tool))
            ):
                raise ProviderRefused("SCRIPT_INVALID", "hold")
    script = parsed.scripts.get(stage, parsed.scripts.get("default"))
    if script is None:
        raise ProviderRefused("SCRIPT_INVALID", "scripts")
    return ScriptedChatModel(
        script=script,
        model_name=parsed.model_name,
        hold_dir=SETTINGS.hold_dir if any(r.hold for r in script.replies) else None,
    )


def scripted_model_check(production: bool) -> None:
    if production:
        try:
            model_factory(SELF_TEST_BODY, "default", True)
        except ProviderRefused as exc:
            if exc.code == "SCRIPTED_MODEL_REFUSED":
                return
            raise
        raise ProviderRefused("SCRIPTED_MODEL_REFUSED")
