"""Compare worker records across newly minted recipient grants."""

import base64
import copy
import re
from uuid import UUID

from mission_control.domain.engine.canonical_json import hash_bytes


def scoped_entries(entries):
    rows = copy.deepcopy(entries)
    (opened,) = [r for r in rows if r["kind"] == "input_opened"]
    facts = opened["facts"]
    grant = facts["path"]
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", grant)
    assert str(UUID(facts["workspace_generation"])) == facts["workspace_generation"]
    facts.update(path="<recipient grant>", workspace_generation="<workspace generation>")
    for row in rows:
        body = row["body"]
        if row["key"].startswith("message:mc:opening:"):
            text = f"Reference score: {grant} (open_reference)"
            assert hash_bytes(text.encode()) == body["hash"]
            body["hash"] = "<granted opening hash>"
        elif row["kind"] == "plan_delivered":
            assert row["key"].endswith("/" + body["hash"])
            row["key"] = row["key"].removesuffix(body["hash"]) + "<delivery hash>"
            body["hash"] = "<delivery hash>"
        elif row["kind"] == "tool_call" and grant in row["excerpt"]:
            raw = base64.b64decode(row["inline"], validate=True)
            assert hash_bytes(raw) == body["hash"] and raw.decode() == row["excerpt"]
            text = raw.decode().replace(grant, "<recipient grant>")
            row.update(inline=base64.b64encode(text.encode()).decode(), excerpt=text)
            body["hash"] = hash_bytes(text.encode())
    return rows
