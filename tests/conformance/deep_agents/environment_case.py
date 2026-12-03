"""Compare two real provider sessions under independently initialized client environments."""

import asyncio
import ipaddress
import json
import os
import subprocess
import sys
from unittest.mock import patch
from uuid import UUID

POISON = {
    "OPENAI_API_BASE": "https://unselected.invalid",
    "OPENAI_BASE_URL": "https://unselected.invalid",
    "LANGSMITH_GATEWAY": "https://unselected.invalid",
    "LANGSMITH_GATEWAY_API_KEY": "synthetic",
    "LANGSMITH_API_KEY": "synthetic",
    "LANGSMITH_TRACING": "true",
    "LANGGRAPH_DEFAULT_RECURSION_LIMIT": "3",
    "LANGGRAPH_STRICT_MSGPACK": "true",
}


async def observe(unit_values, session, hosts):
    from tests.acceptance.test_01_architecture import read_env
    from tests.conformance.deep_agents.case_sets import run_case, tool
    from tests.conformance.deep_agents.record_fixture import real_provider

    from mission_control.adapters.providers.deep_agents.checkpoint_store import config_for
    from mission_control.adapters.providers.deep_agents.scripted_model import ScriptedChatModel
    from mission_control.domain.engine.unit_wire import UnitRef

    unit = UnitRef(
        UUID(unit_values[0]),
        unit_values[1],
        UUID(unit_values[2]),
        unit_values[3],
        int(unit_values[4]),
    )
    requests = []
    original = ScriptedChatModel._chunks

    def message(m):
        return [m.type, m.content, getattr(m, "tool_calls", []), getattr(m, "tool_call_id", None)]

    def capture(model, messages):
        requests.append([message(m) for m in messages])
        yield from original(model, messages)

    async with real_provider(read_env(), unit) as fixture:
        with patch.object(ScriptedChatModel, "_chunks", capture):
            spec, _, _, _ = await run_case(
                fixture, session, replies=[tool("ls", path="/"), {"text": "ok"}]
            )
        config = config_for(spec.ref.handle["thread_id"])
        checkpoints = []
        async for point in spec.native.checkpointer.alist(config):
            values = point.checkpoint["channel_values"]
            checkpoints.append(
                {
                    "step": point.metadata.get("step"),
                    "source": point.metadata.get("source"),
                    "channels": sorted(values),
                    "messages": [message(m) for m in values.get("messages", [])],
                    "files": values.get("files", {}),
                    "window": values.get("_mc_window"),
                    "pending_channels": sorted(item[1] for item in point.pending_writes),
                }
            )
        assert len(requests) == 2 and len(checkpoints) > 2 and hosts
        return {"requests": requests, "checkpoints": checkpoints, "hosts": sorted(hosts)}


async def verify_environment(unit, session):
    command = [
        sys.executable,
        "-m",
        __name__,
        str(unit.tenant),
        unit.application,
        str(unit.run_id),
        unit.address,
        str(unit.attempt),
    ]
    clean = {k: v for k, v in os.environ.items() if k not in POISON}
    observations = []
    for index, env in enumerate((clean, clean | POISON)):
        result = await asyncio.to_thread(
            subprocess.run,
            [*command, str(session + index)],
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        observations.append(json.loads(result.stdout.splitlines()[-1]))
    assert observations[0] == observations[1]


if __name__ == "__main__":
    hosts = set()

    def audit(event, args):
        if event == "socket.getaddrinfo":
            host = args[0]
        elif event == "socket.connect" and isinstance(args[1], tuple):
            host = args[1][0]
        else:
            return
        host = str(host)
        hosts.add(host)
        if host != "localhost":
            try:
                local = ipaddress.ip_address(host).is_loopback
            except ValueError:
                local = False
            if not local:
                raise AssertionError("unexpected provider network host " + host)

    sys.addaudithook(audit)
    print(json.dumps(asyncio.run(observe(sys.argv[1:6], int(sys.argv[6]), hosts))))
