import asyncio
from types import SimpleNamespace

import pytest

from mission_control.application.engine.session_definitions import check_session_definitions
from mission_control.application.ports.faults import ServiceUnavailable
from mission_control.application.ports.provider_port import ProviderRefused
from mission_control.domain.agents.remote_definitions import ProbeFailed
from mission_control.domain.catalog.catalog_items import ToolDefinition
from mission_control.domain.record.entry_types import CatalogUse


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ("unreachable", "mcp:alpha"),
        ("secret", "REMOTE_SERVER_UNREADABLE"),
        ("added", "REMOTE_DEFINITIONS_CHANGED"),
        ("removed", "REMOTE_DEFINITIONS_CHANGED"),
        ("changed", "REMOTE_DEFINITIONS_CHANGED"),
        ("identical", None),
    ],
)
async def test_concurrent_comparison_respects_first_failure(reply, expected):
    pinned = ToolDefinition("original", "old", {})
    servers = [
        SimpleNamespace(
            name=name,
            url=name,
            headers={},
            ref=f"mcp_server:{name}@1",
            hash="sha256:" + "0" * 64,
            definitions=(pinned,),
        )
        for name in ("alpha", "beta")
    ]
    seen = []
    ready = asyncio.Event()

    class Probe:
        async def served(self, tenant, url, headers):
            seen.append(url)
            if len(seen) == 2:
                ready.set()
            await asyncio.wait_for(ready.wait(), timeout=1)
            if url == "beta":
                return (pinned,)
            if reply in ("unreachable", "secret"):
                raise ProbeFailed(reply)
            return {
                "added": (ToolDefinition("new", "", {}),),
                "removed": (),
                "changed": (ToolDefinition("original", "new", {}),),
                "identical": (pinned,),
            }[reply]

    if expected is None:
        await check_session_definitions(servers, "tenant", Probe())
    elif reply == "unreachable":
        with pytest.raises(ServiceUnavailable) as caught:
            await check_session_definitions(servers, "tenant", Probe())
        assert caught.value.reason == expected
    else:
        with pytest.raises(ProviderRefused) as caught:
            await check_session_definitions(servers, "tenant", Probe())
        assert (caught.value.code, caught.value.reason, caught.value.uses) == (
            expected,
            reply,
            (CatalogUse(servers[0].ref, servers[0].hash),),
        )
    assert seen == ["alpha", "beta"]
