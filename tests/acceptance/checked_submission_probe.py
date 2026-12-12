"""Observe the compiler operations with the API's ordinary bindings and live storage."""

import json
from pathlib import Path

import httpx
import pytest
from langchain_core.language_models import BaseChatModel
from temporalio.client import Client
from tests.acceptance.test_01_architecture import bearer, owner_token, read_env

from mission_control.bootstrap.api_process import ApiProcess
from mission_control.bootstrap.process_settings import read_settings
from mission_control.interfaces.http.api_binder import ApiBinder
from mission_control.interfaces.http.health import Health, make_app


async def observe_submission(
    seed: Path, providers: Path, document: bytes, monkeypatch: pytest.MonkeyPatch
) -> dict:
    env = {**read_env(), "MC_SEED_DIR": str(seed), "MC_PROVIDER_TABLE_DIR": str(providers)}
    process = ApiProcess(read_settings("api", env))
    calls: list[str] = []

    def observed(*args: object, **kwargs: object) -> None:
        calls.append("model or workflow invoked")
        raise AssertionError(calls[-1])

    for method in ("generate", "agenerate", "stream", "astream"):
        monkeypatch.setattr(BaseChatModel, method, observed)
    monkeypatch.setattr(Client, "start_workflow", observed)
    app = make_app(Health(), ApiBinder(process.dispatcher, process.operations).routes())
    try:
        await process.services.contract.bind_contract_version(process.services.pool)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://local",
            headers=bearer(owner_token(env)),
        ) as client:

            async def act(name: str, fields: dict) -> dict:
                response = await client.post(
                    f"/v1/acts/{name}",
                    files={
                        "manifest": ("manifest.yaml", document),
                        "request": (None, json.dumps(fields), "application/json"),
                    },
                )
                assert response.status_code == 200, response.text
                return response.json()["reply"]

            composed = await act("workflow_compose", {})
            assert composed["outcome"] == "passed", composed
            checked = composed["check"]
            assert checked["outcome"] == "passed"
            run = await act(
                "launch_submit",
                {
                    "workflow_id": checked["workflow_id"],
                    "lock_hash": checked["lock"]["hash"],
                    "inputs": {"topic": "SDK versions"},
                },
            )
            assert not calls
            return run
    finally:
        await process.services.close_storage()
        await process.services.pool.close()
