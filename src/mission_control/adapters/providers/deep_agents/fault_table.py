"""Only the explicitly transient model exceptions qualify for another attempt."""

import anthropic
from anthropic._exceptions import ServiceUnavailableError
from openai import InternalServerError, RateLimitError

from .scripted_model import ScriptedProviderError, ScriptedRateLimit

PASSING_FAULTS = (
    ScriptedRateLimit,
    RateLimitError,
    ScriptedProviderError,
    InternalServerError,
    anthropic.RateLimitError,
    anthropic.OverloadedError,
    anthropic.InternalServerError,
    ServiceUnavailableError,
)


def status_of(exc: Exception) -> str:
    return (
        "rate_limited"
        if isinstance(exc, (ScriptedRateLimit, RateLimitError, anthropic.RateLimitError))
        else "provider_error"
    )
