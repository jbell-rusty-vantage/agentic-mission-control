"""Defect: a cloud inspection accepts wrong bytes or reads history from another execution."""

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import httpx
import pytest
from temporalio.api.history.v1 import HistoryEvent

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/dev"))
import aieng_cloud as cloud


def test_storage_readback(monkeypatch):
    monkeypatch.setenv("AIENG_DB_PUBLISHABLE_KEY", "test-public")
    monkeypatch.setenv("AIENG_STORAGE_ACCESS_TOKEN", "test-user")
    storage = cloud.planes.load().plane(cloud.STORAGE)
    digest = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    row = ["aieng-workspaces", "folder/a b", digest, 3, "available"]

    def serve(request):
        assert request.method == "GET"
        assert (
            request.url.raw_path
            == b"/storage/v1/object/authenticated/aieng-workspaces/folder/a%20b"
        )
        assert request.headers["authorization"] == "Bearer test-user"
        return httpx.Response(200, content=b"abc")

    with httpx.Client(transport=httpx.MockTransport(serve)) as client:
        assert cloud.read_artifact(client, storage, row)["verified"]
        row[2] = "0" * 64
        assert not cloud.read_artifact(client, storage, row)["verified"]
        row[1] = "../other"
        with pytest.raises(ValueError, match="object path"):
            cloud.read_artifact(client, storage, row)


def test_history_is_pinned(monkeypatch):
    for key in (
        "TEMPORAL_CLOUD_NAMESPACE",
        "TEMPORAL_CLOUD_ADDRESS",
        "TEMPORAL_CLOUD_API_KEY",
        "AIENG_MC_INSTALLATION",
    ):
        monkeypatch.setenv(key, "fixture")
    client = Mock()
    monkeypatch.setattr(cloud.Client, "connect", AsyncMock(return_value=client))
    info = SimpleNamespace(
        run_id="attempt", task_queue="fixture.scheduler", status=None, history_length=3
    )

    async def events(**kwargs):
        for number in (1, 2, 3):
            yield HistoryEvent(event_id=number, event_type=1)

    client.get_workflow_handle.side_effect = [
        SimpleNamespace(describe=AsyncMock(return_value=info)),
        SimpleNamespace(fetch_history_events=events),
    ]
    run = UUID(int=1)
    result = asyncio.run(cloud.temporal(run, 2))
    client.get_workflow_handle.assert_called_with(
        f"mc/fixture/ai-engineer/run/{run}", run_id="attempt"
    )
    assert result["worker_queue"] == "fixture.scheduler"
    assert [event["id"] for event in result["events"]] == [1, 2]
