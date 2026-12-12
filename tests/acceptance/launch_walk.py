"""A verified agent and owner on the local HTTP stack, shared by the launch walks."""

import json
import os
import subprocess
from pathlib import Path
from uuid import uuid4

import httpx
from tests.acceptance.test_01_architecture import (
    ROOT,
    bearer,
    console_script,
    owner_token,
    profile_path,
    read_env,
)

MANIFESTS = ROOT / "tests/tables/compiler/fixtures/manifests"
# The reads the walks send besides the `run_` ones, which are all reads.
READS = frozenset({"launch_plan", "launch_approval", "system_status"})


def install(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [console_script("mission-control"), "install", *args],
        cwd=ROOT,
        env={**os.environ, **read_env()},
        capture_output=True,
        text=True,
        check=False,
        timeout=90,
    )


class LaunchWalk:
    def __init__(self, manifest: Path, inputs: dict, agent: str = "build") -> None:
        self.env = read_env()
        self.url = self.env["MC_API_URL"]
        self.manifest = manifest.read_bytes()
        self.inputs = inputs
        profile = profile_path(self.env).with_name(f"{self.env['MC_INSTALLATION']}-{agent}.json")
        self.agent = json.loads(profile.read_bytes())["token"]
        composed = self.reply(self.request("workflow_compose", {}, document=self.manifest))
        assert composed["outcome"] == "passed", composed
        self.checked = composed["check"]

    def request(
        self,
        operation: str,
        fields: dict,
        *,
        owner: bool = False,
        request_id: str | None = None,
        document: bytes | None = None,
        token: str | None = None,
    ) -> httpx.Response:
        actor = owner_token(self.env) if owner else self.agent
        headers = {
            **bearer(token if token is not None else actor),
            "MC-Request-Id": request_id or uuid4().hex,
        }
        family = "reads" if operation.startswith("run_") or operation in READS else "acts"
        url = f"{self.url}/v1/{family}/{operation}"
        if document is None:
            return httpx.post(url, json=fields, headers=headers, timeout=45)
        return httpx.post(
            url,
            headers=headers,
            files={
                "manifest": ("manifest.yaml", document),
                "request": (None, json.dumps(fields), "application/json"),
            },
            timeout=45,
        )

    @staticmethod
    def reply(response: httpx.Response) -> dict:
        assert response.status_code == 200, response.text
        return response.json()["reply"]

    def submission(
        self, request_id: str | None = None, inputs: dict | None = None
    ) -> httpx.Response:
        fields = {
            "workflow_id": self.checked["workflow_id"],
            "lock_hash": self.checked["lock"]["hash"],
            "inputs": self.inputs if inputs is None else inputs,
        }
        return self.request("launch_submit", fields, document=self.manifest, request_id=request_id)

    def submit(self, request_id: str | None = None) -> dict:
        return self.reply(self.submission(request_id))

    @staticmethod
    def decision(seal: dict, answer: str = "yes") -> dict:
        return {key: seal[key] for key in ("approval_id", "configuration_hash", "plan_hash")} | {
            "renderer_version": 1,
            "answer": answer,
        }
