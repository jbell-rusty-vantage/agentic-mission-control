"""Inject loss of a buffered tool close at the terminal checkpoint boundary."""

from contextlib import contextmanager
from unittest.mock import patch


@contextmanager
def delay_tool_close(batch):
    buffered = []
    original = batch.gather

    async def gather(operations):
        immediate = []
        for op in operations:
            if op["op"] == "close" and op.get("kind") == "tool_call":
                buffered.append(op)
            else:
                immediate.append(op)
        if immediate:
            await original(immediate)

    async def at_terminal_hold():
        keys = [op["key"] for op in buffered]
        assert keys
        await original(buffered)
        buffered.clear()
        return keys

    with patch.object(batch, "gather", gather):
        yield at_terminal_hold
