"""Client for the notebook sandbox bound to a sealed model on this installation."""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit

import httpx


class FenceClosed(ValueError):
    """The sandbox rejected the presented generation or capability epoch."""


def configured(binding: str | None) -> WorkspaceNotebook | None:
    if not binding or not Path(binding).is_file():
        return None
    data = json.loads(Path(binding).read_bytes())
    return WorkspaceNotebook(data["url"], data["credential"], frozenset(data["models"]))


class WorkspaceNotebook:
    def __init__(self, url: str, credential: str, models: frozenset[str] = frozenset()) -> None:
        self.models = models
        origin = urlsplit(url)
        if origin.scheme != "https" and not (
            origin.scheme == "http" and origin.hostname in ("localhost", "127.0.0.1", "::1")
        ):
            raise ValueError("Notebook binding requires TLS or loopback")
        if origin.username or origin.password or origin.query or origin.fragment or not credential:
            raise ValueError("Invalid notebook binding")
        self.url = url.rstrip("/")
        self.credential = credential

    def request(self, op: str, workspace: str, *args: object) -> Any:
        with httpx.Client(trust_env=False, timeout=10) as client:
            response = client.post(
                self.url + "/" + op,
                json={"workspace": workspace, "args": args},
                headers={"Authorization": "Bearer " + self.credential},
            )
        if response.status_code in (403, 404, 409):
            raise FenceClosed("Notebook capability unavailable")
        response.raise_for_status()
        return response.json()["result"]

    def observe(
        self,
        workspace: str,
        target: Mapping[str, object],
        files: Mapping[str, object],
        prior_epoch: int | None,
    ) -> int:
        hashes = {
            name: "sha256:"
            + hashlib.sha256(
                json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
            ).hexdigest()
            for name, data in files.items()
        }
        return int(self.request("observe", workspace, target, hashes, prior_epoch))

    def require_agent(self, workspace: str, epoch: int) -> None:
        self.request("require_agent", workspace, epoch)

    def metadata(self, workspace: str, target: Mapping[str, object]) -> dict[str, Any]:
        return cast(dict[str, Any], self.request("metadata", workspace, target))

    def hold(self, workspace: str, epoch: int, act: str, subject: str) -> int:
        return int(self.request("hold", workspace, epoch, act, subject))

    def person(
        self,
        workspace: str,
        epoch: int,
        act: str,
        subject: str,
        edit: tuple[str, str, bytes] | None = None,
    ) -> dict[str, Any]:
        fields = [edit[0], edit[1], base64.b64encode(edit[2]).decode()] if edit else None
        return cast(dict[str, Any], self.request("person", workspace, epoch, act, subject, fields))

    def export(
        self,
        workspace: str,
        epoch: int,
        handoff: str,
        subject: str,
        key: str,
        name: str,
        expected: str,
    ) -> tuple[bytes, str]:
        data, after = self.request(
            "export", workspace, epoch, handoff, subject, key, name, expected
        )
        return base64.b64decode(data, validate=True), str(after)

    def regrant(self, workspace: str, key: str) -> int:
        return int(self.request("regrant", workspace, key))
