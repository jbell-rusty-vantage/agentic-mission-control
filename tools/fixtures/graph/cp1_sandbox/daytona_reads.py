"""Read back from Daytona itself, as the person holding the account's key: which sandboxes live.

The driver's one read of Daytona (it acts on nothing there). The key comes from the installation's
`.env`, as the person's own; it is passed to the SDK's client and never written anywhere.
"""

import asyncio

from daytona import AsyncDaytona, DaytonaConfig


def live_names(key):
    """The names of the account's sandboxes that are not destroyed."""

    async def go():
        root = AsyncDaytona(DaytonaConfig(api_key=key, shared_hub=False))
        try:
            names, cursor = set(), None
            while True:
                page = await root.v2.list(limit=100, cursor=cursor)
                names.update(b.name for b in page.items if b.name and b.state != "destroyed")
                cursor = page.next_cursor
                if not cursor:
                    return names
        finally:
            await root.close()

    return asyncio.run(go())
