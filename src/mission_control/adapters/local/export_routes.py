"""Installation-owned export routes used by the API at seal and by the work process at delivery."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from mission_control.domain.engine.canonical_json import hash_canonical


def verified_endpoint(endpoint: str) -> str:
    url = urlsplit(endpoint)
    if (
        not url.hostname
        or url.username is not None
        or url.password is not None
        or url.query
        or url.fragment
        or not (
            url.scheme == "https"
            or (url.scheme == "http" and url.hostname in {"127.0.0.1", "localhost", "::1"})
        )
    ):
        raise ValueError("Export endpoints require HTTPS or a loopback HTTP address.")
    return endpoint


@dataclass(frozen=True)
class ExportRoute:
    effect: str
    pin: str
    url: str
    bearer_file: Path | None
    knowledge: dict[str, Any] | None


@dataclass(frozen=True)
class ExportRoutes:
    tenant: str
    application: str
    targets: dict[str, ExportRoute]

    @classmethod
    def load(cls, path: str | Path | None) -> ExportRoutes:
        if not path:
            return cls("", "", {})
        source = Path(path)
        document = json.loads(source.read_bytes())
        tenant = str(UUID(document["tenant"]))
        application = document["application"]
        targets = {}
        for name, value in document["targets"].items():
            effect = value["effect"]
            if not re.fullmatch(r"effect:[A-Za-z0-9_.-]+@[A-Za-z0-9_.-]+", effect):
                raise ValueError("Export routes require an exact effect reference.")
            knowledge = None
            bearer = None
            public = {
                "tenant": tenant,
                "application": application,
                "target": name,
                "effect": effect,
            }
            if name == "knowledge":
                binding_path = source.parent / value["binding_file"]
                knowledge = json.loads(binding_path.read_bytes())
                if (knowledge["mc_tenant"], knowledge["mc_application"]) != (tenant, application):
                    raise ValueError("The knowledge binding belongs to another MC scope.")
                url = verified_endpoint(knowledge["url"])
                public["binding"] = {k: v for k, v in knowledge.items() if k != "issuer_key_file"}
                knowledge["issuer_key_file"] = str(
                    binding_path.parent / knowledge["issuer_key_file"]
                )
            elif name.startswith("application/") and name.removeprefix("application/"):
                url = verified_endpoint(value["url"])
                bearer = source.parent / value["bearer_file"]
                public["url"] = url
            else:
                raise ValueError("Unknown export destination.")
            targets[name] = ExportRoute(effect, hash_canonical(public), url, bearer, knowledge)
        return cls(tenant, application, targets)

    def resolve(self, tenant: str | UUID, application: str, target: str) -> ExportRoute | None:
        if (str(tenant), application) != (self.tenant, self.application):
            return None
        return self.targets.get(target)

    def pin(self, tenant: str | UUID, application: str, target: str) -> str | None:
        route = self.resolve(tenant, application, target)
        return route.pin if route else None

    def effect(self, tenant: str | UUID, application: str, target: str) -> str | None:
        route = self.resolve(tenant, application, target)
        return route.effect if route else None
