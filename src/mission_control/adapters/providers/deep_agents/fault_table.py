"""Only the explicitly transient model exceptions qualify for another attempt."""

from openai import InternalServerError, RateLimitError

from .scripted_model import ScriptedProviderError, ScriptedRateLimit

PASSING_FAULTS = (ScriptedRateLimit, RateLimitError, ScriptedProviderError, InternalServerError)


def status_of(exc: Exception) -> str:
    return (
        "rate_limited" if isinstance(exc, (ScriptedRateLimit, RateLimitError)) else "provider_error"
    )
