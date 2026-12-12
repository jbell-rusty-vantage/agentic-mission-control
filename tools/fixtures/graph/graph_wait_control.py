"""Open an indefinite scoped callback wait and stop it through the ordinary coordinator."""

import argparse
import json
from pathlib import Path
from uuid import uuid4

import yaml
from tools.dev.runs import Client, pages
from tools.fixtures.graph.graph_covered_fixture import start_checked, wait_for
from tools.fixtures.graph.graph_operator_fixture import OWNER
from tools.fixtures.graph.graph_session import save
from tools.fixtures.graph.provision_catalog_fixture import OPS, Fixture, require

from mission_control.adapters.local.missionctl_profile import read_profile_file


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--resume-run", help="Stop this control's already observed open attempt")
    args = parser.parse_args()
    fixture = Fixture(OWNER, None, {}, "s2-wait-" + uuid4().hex[:8] + "-")
    profile = fixture.mint(
        "author",
        "agent",
        "reader",
        OPS,
        [
            "transfer_profile:standard",
            "model:operator-carrier",
            "schema:finding",
            "provider:deep_agents",
        ],
    )
    save(args.out / "callback-wait" / "profile.json", profile)
    author = Client(read_profile_file(Path(profile["profile_file"])))
    owner = Client(read_profile_file(OWNER))
    fresh = Client(read_profile_file(OWNER))
    try:
        stage = {
            "key": "ack",
            "kind": "wait",
            "for": {"callback": "schema:finding@1"},
            "deadline": "none",
        }
        manifest = {
            "manifest_version": 1,
            "workflow": {
                "key": "callback-wait-control",
                "transfer": {"profile": "transfer_profile:standard@1"},
                "environment": {
                    "provider": "provider:deep_agents@0.7.43",
                    "model": "model:operator-carrier@1",
                },
                "stages": [stage],
            },
        }
        root = args.out / "callback-wait"
        if args.resume_run:
            run = args.resume_run
            shown = json.loads((root / run / "submit.json").read_bytes())
            require(shown["run_id"] == run, "Run does not belong to this control")
        else:
            run = start_checked(
                yaml.safe_dump(manifest, sort_keys=False).encode(), owner, author, root, {}
            )
        dest = root / run

        def waiting():
            units = list(pages(fresh.read, run, "run_units", "units"))
            return next(
                (u for u in units if u["address"] == "ack" and u["status"] == "waiting"), None
            )

        try:
            opened = wait_for(waiting, "No waiting attempt")
            require(
                opened["attempt"] == 1 and opened["session_started_at"] is None,
                "Wait opened an agent",
            )
            require(
                opened["wait_detail"] == "callback:schema:finding@1", "Wait lost callback binding"
            )
            save(dest / "outstanding.json", opened)
        finally:
            save(dest / "stop.json", owner.call("control_stop", {"run_id": run}))

        def stopped():
            row = fresh.call("run_show", {"run_id": run})
            return row if row["status"] == "ended" else None

        terminal = wait_for(stopped, "Stop never settled")
        units = list(pages(fresh.read, run, "run_units", "units"))
        save(dest / "terminal.json", {"run": terminal, "units": units})
        require(
            terminal["result"] == "stopped" and units[0]["status"] == "cancelled",
            "Wait survived stop",
        )
        print(dest / "terminal.json")
    finally:
        for client in (author, owner, fresh):
            client.http.close()


if __name__ == "__main__":
    main()
