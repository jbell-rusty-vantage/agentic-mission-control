"""Open a frozen packet or exercise a position-fenced person amendment on the disposable run."""

import argparse
import base64
import hashlib
import json
import time
from pathlib import Path
from uuid import uuid4

from tools.dev.runs import Client, check_evidence, evidence
from tools.fixtures.graph.graph_session import save
from tools.fixtures.graph.provision_catalog_fixture import ROOT, require

from mission_control.adapters.local.missionctl_profile import read_profile_file
from mission_control.domain.engine.canonical_json import hash_canonical


def raw(client, mode, name, args):
    reply = client.http.post(
        f"/v1/{mode}/{name}", json=args, headers={"MC-Request-Id": uuid4().hex}
    )
    return {"status": reply.status_code, "envelope": reply.json()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["extend", "packet", "named", "fence"])
    parser.add_argument("folder", type=Path)
    options = parser.parse_args()
    path = options.folder
    run = path.name
    owner = Client(
        read_profile_file(
            ROOT / "deployments/local/.generated/profile/.missionctl/belllabs-local.json"
        )
    )
    try:
        if options.action == "fence":
            holds = path.parent.parent / "steering-hold"
            for _ in range(300):
                if (holds / "pass.reached").exists():
                    break
                time.sleep(0.15)
            require((holds / "pass.reached").exists(), "Passing verdict did not reach the boundary")
            try:
                fields = {
                    "run_id": run,
                    "address": "reports/iter:2/verify",
                    "attempt": 1,
                    "output": "result",
                    "revision": 1,
                }
                verdict = owner.call("run_output_body", fields)
                require(
                    json.loads(base64.b64decode(verdict["data_base64"]))["accepted"] is True,
                    "No passing candidate",
                )
                save(path / "passing-before-fence.json", verdict)
                stopped = raw(owner, "acts", "control_stop", {"run_id": run})
                require(
                    stopped["envelope"].get("reply", {}).get("run_id") == run, "Person stop failed"
                )
                save(path / "person-stop.json", stopped)
            finally:
                (holds / "pass.release").touch()
            return
        if options.action == "extend":
            position = owner.call("run_show", {"run_id": run})["position"]
            fields = {"run_id": run, "address": "reports", "position": position, "limit": 2}
            for label, args in (
                ("stale", fields | {"position": position - 1}),
                ("first", fields),
                ("retry", fields),
            ):
                envelope = raw(owner, "acts", "control_extend_limit", args)
                save(path / ("extend-" + label + ".json"), envelope)
                answered = envelope["envelope"]
                require(
                    answered["refusals"][0]["code"] == "TARGET_CHANGED"
                    if label == "stale"
                    else answered["reply"]["state"] == "accepted",
                    "Unexpected cap response",
                )
            for _ in range(100):
                view = owner.call("run_show", {"run_id": run})
                if view["status"] == "ended":
                    break
                time.sleep(0.4)
            require(view["accepted"] is True, "Extended loop did not accept")
            save(path / "after-extension.json", view)
            evidence(owner, run, path / "after-extension", "loop-cap-extension", None)
            require(not check_evidence(path / "after-extension"), "Export or digest mismatch")
            return
        address = "publish_review" if options.action == "named" else "reports/iter:1/review"
        fields = {"run_id": run, "address": address, "round": 1}
        first = raw(owner, "reads", "run_round", fields)
        save(path / "reviewer-open.json", first)
        if options.action == "named":
            require(
                first["envelope"].get("reply") is None,
                "Sponsor obtained a named second-person packet",
            )
            source = {"address": "write", "attempt": 1, "output": "lesson", "revision": 1}
        else:
            reply = first["envelope"]["reply"]
            require(
                reply["packet_hash"] == hash_canonical(reply["packet"]), "Packet digest differs"
            )
            second = raw(owner, "reads", "run_round", fields)
            require(second["envelope"]["reply"] == reply, "Refresh moved the packet")
            save(path / "reviewer-refresh.json", second)
            item = reply["packet"]["entries"][0]
            source = {k: item[k] for k in ("address", "attempt", "output", "revision")}
        grant = owner.call("run_output", source | {"run_id": run})
        body = owner.call("run_output_body", source | {"run_id": run})
        data = base64.b64decode(body["data_base64"])
        require(
            "sha256:" + hashlib.sha256(data).hexdigest() == grant["revision"]["hash"],
            "Output body changed",
        )
        if options.action == "named":
            require(data == b"Course: inspect a point.\n", "Unexpected chapter 14 first lesson")
        else:
            require(
                item["revision_id"] == grant["revision"]["revision_id"]
                and item["hash"] == body["hash"],
                "Viewer opened a different revision",
            )
        save(path / "reviewed-source-revision.json", grant)
        (path / "reviewed-source.txt").write_bytes(data)
        if options.action == "packet":
            packet = reply["packet"]
            display = [
                f"# Checkpoint round {packet['round']}",
                "",
                f"Workflow owner · Run `{run}` · Position {packet['cutoff']}",
                "",
                f"Checkpoint `{packet['address']}`",
                "",
                f"Packet digest `{reply['packet_hash']}`",
                "",
                f"The owner opened [{item['binding']}](reviewed-source.txt), "
                f"revision `{item['revision_id']}` ({len(data)} bytes).",
                "",
                "## Frozen packet",
                "",
                "```json",
                json.dumps(packet, ensure_ascii=False, indent=2),
                "```",
                "",
            ]
            (path / "owner-packet.md").write_text("\n".join(display), encoding="utf-8")
        stale = raw(owner, "reads", "run_round", fields | {"round": 2})
        require(stale["envelope"].get("reply") is None, "Opened unissued packet")
        save(path / "unissued-round.json", stale)
    finally:
        owner.http.close()


if __name__ == "__main__":
    main()
