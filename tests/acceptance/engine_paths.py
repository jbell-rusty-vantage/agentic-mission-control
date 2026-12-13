"""The accepted and rejected release paths of the six-stage F1 fixture."""

import asyncio
import json
import shutil
from pathlib import Path
from uuid import UUID

import yaml
from tests.acceptance.engine_recovery_walks import history
from tests.acceptance.engine_walk import configured, fixture_agent, launch, wait_for_end
from tests.acceptance.launch_walk import MANIFESTS, LaunchWalk
from tests.acceptance.record_read_walks import storage
from tests.acceptance.test_03_manifest_and_compiler import FIXTURES
from tests.acceptance.test_04_launch import database

from mission_control.domain.engine.canonical_json import hash_bytes, write_canonical


def audit_selection(walk, run, source_hash, source_size):
    fields = {"run_id": run, "address": "audit/attempt:1/session:1"}
    entries = []
    while True:
        page = walk.reply(walk.request("run_entries", fields))
        entries.extend(page["entries"])
        if page["next"] is None:
            break
        fields["after"] = page["next"]
    (delivered,) = [e for e in entries if e["kind"] == "plan_delivered"]
    document = walk.reply(
        walk.request("run_entry", {"run_id": run, "address": delivered["address"]})
    )
    items = json.loads(document["text"])["items"]
    (selected,) = [item for item in items if item["binding"] == "vendor_ids"]
    value = write_canonical(["acme", "globex"])
    assert (selected["source_hash"], selected["source_size"], selected["select"]) == (
        source_hash,
        source_size,
        "/vendors",
    )
    assert (selected["hash"], selected["size"], selected["media_type"]) == (
        hash_bytes(value),
        len(value),
        "application/json",
    )

    async def verify_bytes():
        async with storage(walk.env) as (custody, scope, _):
            assert await custody.get(scope.tenant, selected["hash"]) == value
            original = await custody.get(scope.tenant, source_hash)
            assert len(original) == source_size and json.loads(original)["vendors"] == json.loads(
                value
            )

    asyncio.run(verify_bytes())


def f1_walk():
    scope = {"deep": True, "depth": 3, "vendors": ["acme", "globex"]}
    return LaunchWalk(
        MANIFESTS / "f1.yaml", {"topic": "agent SDKs", "scope": scope}, fixture_agent()
    )


def f1_path(folder: Path, accepted: bool, engine_run_ids: set[UUID]):
    seed = folder / "seed"
    shutil.copytree(FIXTURES / "seed_f1", seed)
    if not accepted:
        model = seed / "model/default@1.yaml"
        body = yaml.safe_load(model.read_bytes())
        body["body"]["scripts"]["scan_deep"] = {
            "replies": [{"text": "I could not read the vendors' documentation."}],
            "when_exhausted": "repeat_last",
        }
        model.write_text(yaml.safe_dump(body), encoding="utf-8")
    with configured(seed):
        walk = f1_walk()
        scope = walk.inputs["scope"]
        seal = launch(walk)
        run = seal["run_id"]
        # AC-11 must check the journal even when a later delivery assertion fails.
        engine_run_ids.add(UUID(run))
        wait_for_end(walk, seal, accepted=accepted)
        units = {
            u["address"]: u for u in walk.reply(walk.request("run_units", {"run_id": run}))["units"]
        }
        statuses = {key: unit["status"] for key, unit in units.items()}
        assert statuses == {
            "plan": "accepted",
            "scan_deep": "accepted" if accepted else "rejected",
            "scan_quick": "skipped",
            "merge": "accepted" if accepted else "cancelled",
            "audit": "accepted" if accepted else "cancelled",
            "triage": "skipped" if accepted else "accepted",
        }
        assert units["scan_quick"]["reason"] == "route_not_taken"
        release = {"accepted": "release", "cancelled": "closed", "skipped": "skip"}
        for unit in units.values():
            if unit["status"] in release:
                assert unit["release_result"] == release[unit["status"]]
        with database(walk.env) as conn:

            def rows(query):
                return conn.execute(query, (run,)).fetchall()

            assert set(
                rows(
                    "SELECT upstream,consumer,form,outcome "
                    "FROM mission_control.edge_outcome WHERE run_id=%s"
                )
            ) == {
                ("plan", "scan_deep", "route", "taken"),
                ("plan", "scan_quick", "route", "not_taken"),
                ("scan_deep", "triage", "on_reject", "not_taken" if accepted else "taken"),
            }
            facts = {
                (a, k): v
                for a, k, v in rows(
                    "SELECT address,name,value FROM mission_control.fact WHERE run_id=%s"
                )
            }
            required = {("plan", key): value for key, value in scope.items()}
            if accepted:
                required.update(
                    {
                        ("scan_deep", "sdk_count"): 2,
                        ("merge", "stat_total"): 2,
                        ("merge", "coverage"): 1.0,
                        ("merge", "top_vendor"): "acme",
                        ("merge", "has_beta"): True,
                        ("merge", "vendor_ids"): scope["vendors"],
                    }
                )
            assert facts == required
            heads = {}
            for address, output, digest, size, published, decided in rows(
                "SELECT h.address,h.output,h.hash,h.size,h.accepted_at,a.decided_at "
                "FROM mission_control.accepted_head h "
                "JOIN mission_control.unit_attempt a USING(run_id,address,attempt) "
                "WHERE h.run_id=%s"
            ):
                assert published == decided
                heads[address, output] = digest, size
            expected = {("plan", "brief")}
            expected.update(
                {
                    ("scan_deep", "sdks"),
                    ("merge", "report"),
                    ("merge", "stats"),
                    ("audit", "findings"),
                }
                if accepted
                else {("triage", "note")}
            )
            assert heads.keys() == expected
            plans = {
                a: (turns, {e["binding"]: e for e in plan["entries"]})
                for a, turns, plan in rows(
                    "SELECT address,repair_turns,plan "
                    "FROM mission_control.unit_attempt WHERE run_id=%s"
                )
            }
            assert plans["scan_deep"][0] == 2
            check_sources(plans, heads)
            if accepted:
                assert units["triage"]["reason"] == "route_not_taken"
                audit_selection(walk, run, *heads["merge", "stats"])
                assert "deep_notes" not in plans["merge"][1]
                (sdks,) = plans["merge"][1]["sdks"]["sources"]
                assert (
                    sdks["unit"],
                    sdks["output"],
                    sdks["status"],
                    sdks["hash"],
                    sdks["size"],
                ) == ("scan_deep", "sdks", "accepted", *heads["scan_deep", "sdks"])
                assert [
                    (s["unit"], s["status"], s["hash"])
                    for s in plans["audit"][1]["scan_notes"]["sources"]
                ] == [("scan_quick", "skipped", None), ("scan_deep", "absent", None)]
            else:
                scan = units["scan_deep"]
                assert (scan["held"], scan["attempt"], scan["settlement"]) == (
                    False,
                    1,
                    "incomplete",
                )
                assert "deep_notes" not in plans["triage"][1]
                for name, source in [("merge", "scan_deep"), ("audit", "merge")]:
                    assert (units[name]["reason"], units[name]["reason_detail"]) == (
                        "upstream_not_accepted",
                        source,
                    )
                    assert name not in plans
        asyncio.run(history(walk, run, "ac2" if accepted else "ac3"))
        return run


def check_sources(plans, heads):
    for _, bindings in plans.values():
        for binding in bindings.values():
            for source in binding["sources"]:
                if not source["unit"]:
                    continue
                identity = (source["unit"], source["output"])
                if identity in heads:
                    assert (source["status"], source["hash"], source["size"]) == (
                        "accepted",
                        *heads[identity],
                    )
                else:
                    assert source["status"] in {"absent", "skipped", "rejected", "cancelled"}
                    assert (source["hash"], source["size"]) == (None, None)
