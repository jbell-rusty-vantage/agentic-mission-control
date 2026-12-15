"""Pin a development proxy to selected provider origins. MC and KS calls stay direct."""

from __future__ import annotations

import ssl
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

# The proxy is a transport choice only. Tenant host grants still govern each secret.
MODEL_HOSTS = frozenset({"api.openai.com", "api.anthropic.com"})
MCP_HOSTS = frozenset(
    {"api.firecrawl.dev", "mcp.firecrawl.dev", "api.tavily.com", "mcp.tavily.com"}
)


@dataclass(frozen=True)
class ProviderProxy:
    """Carry only the explicit proxy and TLS context, never an ambient SDK configuration."""

    endpoint: str = field(repr=False)
    tls: ssl.SSLContext = field(repr=False)

    @classmethod
    def from_environment(cls, environment: Mapping[str, str]) -> ProviderProxy:
        """Build once at opt-in startup. Reject invalid configurations without printing values."""
        endpoint = environment.get("HTTPS_PROXY", "")
        certificate = environment.get("SSL_CERT_FILE")
        try:
            parts = urlsplit(endpoint)
            if (
                environment.get("MC_PRODUCTION") != "false"
                or parts.scheme not in {"http", "https"}
                or not parts.hostname
                or parts.username is not None
                or parts.password is not None
                or parts.port == 0
                or parts.path not in {"", "/"}
                or parts.query
                or parts.fragment
                or any(char.isspace() for char in endpoint)
                or (certificate is not None and not Path(certificate).is_absolute())
            ):
                raise ValueError
            context = ssl.create_default_context(cafile=certificate)
        except (ValueError, OSError):
            raise ValueError(
                "Invalid development proxy, certificate or production setting"
            ) from None
        return cls(endpoint, context)

    def options(self, url: str, allowed: frozenset[str]) -> dict[str, Any]:
        """Return explicit HTTP client options for this HTTPS destination only."""
        parts = urlsplit(url)
        if parts.hostname in {"127.0.0.1", "localhost", "::1"}:
            return {}
        if (
            parts.scheme != "https"
            or parts.hostname not in allowed
            or parts.port not in {None, 443}
            or parts.username is not None
            or parts.password is not None
        ):
            raise ValueError("Unapproved development proxy destination")
        return {"proxy": self.endpoint, "verify": self.tls, "follow_redirects": False}
