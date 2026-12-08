"""Materialize named projections from the accepted member revisions in a sealed map plan."""

import json
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from mission_control.domain.engine.canonical_json import hash_bytes


async def subgraph_outputs(
    plan: Mapping[str, Any], get_blob: Callable[[str], Awaitable[bytes]]
) -> dict[str, Any]:
    result = {}
    for name, source in plan["subgraph_exports"].items():
        data = await get_blob(source["hash"])
        if len(data) != source["size"] or hash_bytes(data) != source["hash"]:
            raise ValueError("selected subgraph export failed its custody check")
        if source["form"] in ("collection", "structured"):
            value = json.loads(data)
        elif source["form"] == "text":
            value = data.decode("utf-8")
        else:
            value = data
        result[name] = value
    return result


async def map_outputs(
    plan: Mapping[str, Any], get_blob: Callable[[str], Awaitable[bytes]]
) -> dict[str, Any]:
    members = plan["map_members"]
    outputs = {"results": members}
    for name, form in plan["map_projections"].items():
        field = name.removeprefix("results.")
        rows = []
        for member in members:
            if member["status"] != "accepted":
                if form != "collection":
                    rows.append(dict(member))
                continue
            head = member["outputs"].get(field)
            if head is None:
                if form != "collection":
                    rows.append({"key": member["key"], "status": "absent"})
                continue
            data = await get_blob(head["hash"])
            if len(data) != head["size"] or hash_bytes(data) != head["hash"]:
                raise ValueError("map member revision failed its custody check")
            media = (head["media_type"] or "").split(";", 1)[0]
            if media == "application/json" or media.endswith("+json"):
                value = json.loads(data)
            elif media.startswith("text/"):
                value = data.decode("utf-8")
            else:
                value = {
                    "revision_id": head["revision_id"],
                    "hash": head["hash"],
                    "media_type": head["media_type"],
                    "size": head["size"],
                }
            if form == "collection":
                if not isinstance(value, list):
                    raise ValueError("collection projection expected a list")
                rows.extend(value)
            else:
                rows.append({"key": member["key"], "status": "accepted", "value": value})
        outputs[name] = rows if form == "collection" else {"items": rows}
    return outputs
