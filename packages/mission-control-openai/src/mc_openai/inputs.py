"""Convert trusted operator bindings at the last boundary before an SDK request."""

from __future__ import annotations

import base64
import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from . import Payload
from .catalog import Refused


def uploads(call: str, args: Payload) -> None:
    """Convert only declared multipart fields, never interpret arbitrary payload paths."""
    fields = {
        "files.create": ["file"],
        "containers.files.create": ["file"],
        "skills.create": ["files"],
        "skills.versions.create": ["files"],
        "images.edit": ["image", "mask", "markup"],
        "images.create_variation": ["image"],
        "audio.transcriptions.create": ["file"],
        "audio.translations.create": ["file"],
    }
    for name in fields.get(call, ()):
        if name in args:
            value = args[name]
            args[name] = (
                [_file(item) for item in value] if isinstance(value, list) else _file(value)
            )


def _file(value: Payload) -> tuple[str, bytes]:
    name = value["filename"]
    if (
        not name
        or re.search(r"[\\:\x00-\x1f]", name)
        or any(part in {"", ".", ".."} for part in name.split("/"))
    ):
        raise Refused("Use a relative upload filename.")
    try:
        return name, base64.b64decode(value["base64"], validate=True)
    except ValueError:
        raise Refused("Invalid base64 upload.") from None


class Bindings:
    """Restrict credential aliases to approved MCP and hosted container destinations."""

    def __init__(self, environment: Mapping[str, str], send: bool):
        self.environment = environment
        self.send = send
        self.values: set[str] = set()

    def _secret(self, value: object, destination: str) -> str:
        if not isinstance(value, dict) or value.keys() != {"$secret"}:
            raise Refused("Provide a secret alias instead of an inline credential.")
        alias = value["$secret"]
        if not isinstance(alias, str) or not re.fullmatch("[A-Z][A-Z0-9_]*", alias):
            raise Refused("Invalid secret alias.")
        if not self.send:
            return "preview"
        prefix = "MC_OPENAI_SECRET_" + alias
        secret = self.environment.get(prefix)
        if not secret or not destination or self.environment.get(prefix + "_TARGET") != destination:
            raise Refused("Missing secret or destination mismatch.")
        if self.environment.get("OPENAI_API_KEY") and self.environment["OPENAI_API_KEY"] in secret:
            raise Refused("Provider key cannot be forwarded.")
        self.values.add(secret)
        return secret

    def _network(self, environment: Payload) -> None:
        policy = environment.get("network_policy") or {}
        for entry in policy.get("domain_secrets", []):
            domain = entry.get("domain")
            if policy.get("type") != "allowlist" or domain not in policy.get("allowed_domains", []):
                raise Refused("Domain secret requires an allowed domain.")
            entry["value"] = self._secret(entry.get("value"), domain)

    def bind(self, call: str, args: Payload) -> None:
        """Do not expand secrets in model input, goal text, metadata or stored batch files."""
        if call == "containers.create":
            self._network(args)
        if call in {
            "responses.create",
            "beta.responses.create",
            "responses.input_tokens.count",
            "beta.responses.input_tokens.count",
        }:
            for tool in args.get("tools") or []:
                if not isinstance(tool, dict):
                    raise Refused("Expected a tool object.")
                if tool.get("type") == "shell":
                    self._network(tool.get("environment") or {})
                if tool.get("type") == "mcp":
                    if bool(tool.get("server_url")) == bool(tool.get("connector_id")):
                        raise Refused("MCP requires one server_url or connector_id.")
                    target = tool.get("server_url") or tool.get("connector_id")
                    if not isinstance(target, str):
                        raise Refused("Expected an MCP destination string.")
                    if tool.get("server_url") and urlsplit(target).scheme != "https":
                        raise Refused("Use HTTPS for remote MCP.")
                    if "authorization" in tool:
                        tool["authorization"] = self._secret(tool["authorization"], target)
                    for name, value in (tool.get("headers") or {}).items():
                        tool["headers"][name] = self._secret(value, target)
        self._reject_unbound(args)

    def _reject_unbound(self, value: object) -> None:
        if isinstance(value, list):
            for item in value:
                self._reject_unbound(item)
        if isinstance(value, dict):
            if "$secret" in value:
                raise Refused("Secret alias outside a supported credential field.")
            for item in value.values():
                self._reject_unbound(item)

    def redact(self, value: Any) -> Any:
        """Sanitize SDK echoes before printing results or saving receipts."""
        if isinstance(value, dict):
            return {self.redact(key): self.redact(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self.redact(item) for item in value]
        if isinstance(value, str):
            for secret in self.values:
                value = value.replace(secret, "[redacted]")
        return value
