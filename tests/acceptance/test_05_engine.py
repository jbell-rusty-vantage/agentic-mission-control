"""Step 2 engine acceptance walks over the API, installed PostgreSQL and Temporal."""

import asyncio
import shutil
import time
from itertools import pairwise
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import yaml
from tests.acceptance.engine_paths import f1_path
from tests.acceptance.engine_recovery_walks import (
    attempt_row,
    await_start,
    connect_run,
    executions,
    history,
    restart_worker,
    starts,
    verify_projections,
)
from tests.acceptance.engine_walk import (
    configured,
    fixture_agent,
    held_run,
    launch,
    wait_for_end,
)
from tests.acceptance.launch_walk import MANIFESTS, LaunchWalk
from tests.acceptance.process_crash import kill_worker
from tests.acceptance.test_01_architecture import ROOT, read_env, stack_module
from tests.acceptance.test_03_manifest_and_compiler import FIXTURES
from tests.acceptance.test_04_launch import database

from mission_control.adapters.postgres.postgres_run_ledger import PostgresRunLedger
from mission_control.adapters.postgres.scope import AsyncpgLoginPool, Scope
from mission_control.adapters.postgres.wrappers import functions, reads
from mission_control.application.ports.run_ledger_port import LedgerRefusal
from mission_control.domain.engine.scheduler.scheduler import CURRENT_SCHEDULER
from mission_control.domain.engine.unit_wire import UnitRef
from mission_control.domain.surface.edge_types import TenantId
from mission_control_db_contract.disposable import find_generated_folder

CRITERIA = (
    "AC-1",
    "AC-2",
    "AC-3",
    "AC-4",
    "AC-5",
    "AC-6",
    "AC-7",
    "AC-8",
    "AC-9",
    "AC-10",
    "AC-12",
    "AC-11",
)


@pytest.fixture(scope="module")
def engine_run_ids():
    return set()


@pytest.fixture(scope="module")
def watched_f0(engine_run_ids):
    with held_run() as (walk, seal, release):
        engine_run_ids.add(UUID(seal["run_id"]))
        fields = {"run_id": seal["run_id"]}
        active = walk.reply(walk.request("run_show", fields))
        scan, summary = walk.reply(walk.request("run_units", fields))["units"]
        release.touch()
        wait_for_end(walk, seal)
    return walk, seal, active, scan, summary


def test_ac_1_f0_from_start_to_end(watched_f0):
    walk, seal, active, scan, summary = watched_f0
    fields = {"run_id": seal["run_id"]}
    assert active["status"] == "active"
    assert (
        active["units"]["running"]
        == active["units"]["blocked"]
        == active["waiting"]["upstream"]
        == 1
    )
    assert (
        scan["address"],
        scan["status"],
        scan["attempt"],
        scan["wait_reason"],
        scan["release_result"],
    ) == ("scan", "running", 1, None, "release")
    assert (
        summary["address"],
        summary["status"],
        summary["wait_reason"],
        summary["wait_detail"],
        summary["release_result"],
    ) == ("summarize", "blocked", "upstream", "scan", "wait")
    all_units = walk.reply(walk.request("run_units", fields))
    accepted = walk.reply(walk.request("run_units", {**fields, "status": "accepted", "limit": 25}))
    assert accepted == all_units and accepted["page"]["next"] is None
    assert [u["address"] for u in accepted["units"]] == ["scan", "summarize"]
    for unit in accepted["units"]:
        assert (
            unit["held"],
            unit["attempt"],
            unit["wait_reason"],
            unit["release_result"],
            unit["settlement"],
        ) == (False, 1, None, "release", "complete")
        times = [
            unit[k]
            for k in (
                "ready_at",
                "admitted_at",
                "start_requested_at",
                "session_started_at",
                "first_model_call_at",
                "settled_at",
                "decided_at",
            )
        ]
        assert all(times) and times == sorted(times)
    missing = walk.request("run_show", {"run_id": str(uuid4())}).json()["refusals"][0]
    assert (missing["code"], missing["kind"], missing["retry_safe"]) == (
        "RUN_NOT_FOUND",
        "fixable",
        False,
    )
    invalid = walk.request("run_units", {**fields, "limit": 7}).json()["refusals"][0]
    assert invalid["code"] == "REQUEST_INVALID"
    assert_run_rows(walk.env, seal)
    from tests.acceptance.engine_histories import assert_histories

    asyncio.run(assert_histories(walk.env, seal["run_id"]))
    asyncio.run(history(walk, seal["run_id"], "ac1"))


def test_ac_2_accepted_f1(tmp_path, engine_run_ids):
    f1_path(tmp_path, True, engine_run_ids)


def test_ac_3_rejected_f1(tmp_path, engine_run_ids):
    f1_path(tmp_path, False, engine_run_ids)


def assert_run_rows(env, seal):
    run = (seal["run_id"],)
    with database(env) as conn:
        ticks = conn.execute(
            "SELECT woke, work, started_at, load_ms, step_ms, apply_ms FROM "
            "mission_control.tick_record "
            "WHERE run_id=%s ORDER BY started_at",
            run,
        ).fetchall()
        assert ticks[0][0] == ["start"] and ticks[0][1]["start"][0][0] == "scan"
        # A settlement can request another immediate tick. Temporal appends
        # any hint received while dispatching that work after the "more" wake.
        for previous, current in pairwise(ticks):
            if previous[1]["more"]:
                assert current[0] in (["more"], ["more", "unit_settled"])
            else:
                assert current[0] in (["unit_settled"], ["reconcile"])
        assert ticks[-1][1]["more"] is False and ticks[-1][1]["ended"] == "completed"
        for _, work, at, load, step, apply in ticks:
            assert min(load, step, apply) >= 0
            for address, attempt, *_ in work["start"]:
                (settled,) = conn.execute(
                    "SELECT settled_at FROM mission_control.unit_attempt "
                    "WHERE run_id=%s AND address=%s AND attempt=%s",
                    (*run, address, attempt),
                ).fetchone()
                assert settled >= at
        assert conn.execute(
            "SELECT scheduler FROM mission_control.effective_run_configuration WHERE run_id=%s", run
        ).fetchone() == (CURRENT_SCHEDULER,)
        assert conn.execute(
            "SELECT sponsor_id IS NOT NULL AND started_at <= ended_at FROM mission_control.run "
            "WHERE id=%s",
            run,
        ).fetchone() == (True,)
        journal = conn.execute(
            "SELECT position,kind,source,event_type,body FROM mission_control.run_journal WHERE "
            "run_id=%s ORDER BY position",
            run,
        ).fetchall()
        decisions = [r for r in journal if r[1] == "decision"]
        assert decisions[0][2] == "start" and [
            u["address"] for u in decisions[0][4]["created"]
        ] == ["scan", "summarize"]
        assert next(r[0] for r in journal if r[3] == "run.started") > decisions[0][0]
        assert sum(r[3] == "run.ended" for r in journal) == 1
        assert conn.execute(
            "SELECT position FROM mission_control.run_head WHERE run_id=%s AND scope=''", run
        ).fetchone() == (decisions[-1][0],)
        entries = conn.execute(
            "SELECT unit_address,array_agg(kind ORDER BY seq) FROM mission_control.entry WHERE "
            "run_id=%s GROUP BY unit_address ORDER BY unit_address",
            run,
        ).fetchall()
        assert [a for a, _ in entries] == ["scan", "summarize"]
        assert all(
            kinds[0] == "session_started"
            and "output_submitted" in kinds
            and kinds[-1] == "session_ended"
            for _, kinds in entries
        )
        heads = conn.execute(
            "SELECT h.address,h.output,b.state FROM mission_control.accepted_head h JOIN "
            "mission_control.blob b USING(tenant_id,hash) WHERE h.run_id=%s ORDER BY h.address",
            run,
        ).fetchall()
        assert heads == [("scan", "sdks", "present"), ("summarize", "summary", "present")]
        conn.execute("SET LOCAL ROLE mc_installation")
        assert conn.execute(
            "SELECT EXISTS(SELECT FROM mission_control.work_capacity WHERE queue_class='agent' "
            "AND slots=4 AND alive_at>now()-interval '180 seconds')"
        ).fetchone() == (True,)


def test_ac_4_declared_ceiling(engine_run_ids):
    with held_run(ceiling=True) as (walk, seal, release):
        engine_run_ids.add(UUID(seal["run_id"]))
        fields = {"run_id": seal["run_id"]}
        left, right = walk.reply(walk.request("run_units", fields))["units"]
        assert (right["address"], right["status"]) == ("right", "running")
        assert (
            left["address"],
            left["status"],
            left["wait_reason"],
            left["wait_detail"],
            left["release_result"],
        ) == ("left", "ready", "declared_cap", "max_sessions", "release")
        assert walk.reply(walk.request("run_show", fields))["waiting"]["declared_cap"] == 1
        release.touch()
        wait_for_end(walk, seal)
        left, right = walk.reply(walk.request("run_units", fields))["units"]
        assert left["status"] == right["status"] == "accepted"
        assert left["admitted_at"] >= right["decided_at"]


def test_ac_5_recovery_within_and_after_the_silence_bound(engine_run_ids):
    for prolonged, hold in [(False, "scan_running"), (True, "scan_down")]:
        with held_run(hold_name=hold) as (walk, seal, release):
            engine_run_ids.add(UUID(seal["run_id"]))
            run = seal["run_id"]
            kill_worker("work", walk.env)
            if prolonged:
                with database(walk.env) as conn:
                    first, second = await_start(conn, run, "scan", 2, 480, 1)
                assert (second[0] - first[0]).total_seconds() >= 180
                assert second[1] == ["reconcile"]
            release.touch()
            restart_worker(
                "work",
                "--set",
                f"MC_HOLD_DIR={release.parent}",
                "--set",
                f"MC_SEED_DIR={release.parent / 'seed'}",
            )
            wait_for_end(walk, seal)
            with database(walk.env) as conn:
                assert len(starts(conn, run, "scan")) == (2 if prolonged else 1)
            (row,) = attempt_row(walk, run, "scan")
            assert row[:2] == (1, "complete")

            async def verify(walk, run, prolonged):
                client, identity = await connect_run(walk, run)
                await executions(client, identity + "/scan/attempt:1", ["COMPLETED"])
                await history(walk, run, None if prolonged else "ac5")

            asyncio.run(verify(walk, run, prolonged))
            log = (find_generated_folder(ROOT) / "logs/scheduler.log").read_text(errors="replace")
            assert not any(
                run in line and "/scan/" in line and "Could not start unit" in line
                for line in log.splitlines()
            )


def test_ac_6_scheduler_lost_after_the_tick_commit(engine_run_ids):
    with configured(FIXTURES / "seed_f0"):
        walk = LaunchWalk(MANIFESTS / "f0.yaml", {"topic": "agent SDKs"}, fixture_agent())
        seal = launch(walk)
        engine_run_ids.add(UUID(seal["run_id"]))
        run = seal["run_id"]
        with database(walk.env) as conn:
            (row,) = await_start(conn, run, "summarize", 1, 120, 0.01)
        kill_worker("scheduler", walk.env)
        restart_worker("scheduler")
        wait_for_end(walk, seal)
        with database(walk.env) as conn:
            assert starts(conn, run, "summarize") == [row]

        async def verify():
            client, identity = await connect_run(walk, run)
            await executions(client, identity + "/summarize/attempt:1", ["COMPLETED"])
            recorded = await history(walk, run)
            scheduled_ids = set()
            for event in recorded.events:
                if event.HasField("activity_task_scheduled_event_attributes"):
                    task = event.activity_task_scheduled_event_attributes
                    (inp,) = await client.data_converter.decode(task.input.payloads)
                    if inp["tick_id"] == str(row[2]):
                        scheduled_ids.add(event.event_id)
            (scheduled_id,) = scheduled_ids
            for event in recorded.events:
                if event.HasField("activity_task_completed_event_attributes"):
                    completed = event.activity_task_completed_event_attributes
                    if completed.scheduled_event_id == scheduled_id:
                        started = next(
                            e for e in recorded.events if e.event_id == completed.started_event_id
                        )
                        attempt = started.activity_task_started_event_attributes.attempt
                        (result,) = await client.data_converter.decode(completed.result.payloads)
                        assert [
                            (
                                s["unit"]["address"],
                                s["unit"]["attempt"],
                                s["kind"],
                                s["plan_hash"],
                                s["configuration_hash"],
                                s["repair_turns"],
                            )
                            for s in result["start"]
                        ] == [tuple(s) for s in row[3]["start"]]
                        assert (
                            result["cancel"] == row[3]["cancel"]
                            and result["ended"] == row[3]["ended"]
                        )
                        print(f"Committed tick {row[2]} completed on activity attempt {attempt}")
                        return
            pytest.fail("The committed tick has no recorded activity completion")

        asyncio.run(verify())


def test_ac_7_terminated_run_restarts_under_the_same_id(engine_run_ids):
    start_id = uuid4().hex
    with held_run(hold_name="scan_held", start_id=start_id) as (walk, seal, release):
        engine_run_ids.add(UUID(seal["run_id"]))
        fields = {"run_id": seal["run_id"]}
        original = seal["start_reply"]

        async def terminate():
            client, identity = await connect_run(walk, seal["run_id"])
            await client.get_workflow_handle(identity).terminate(reason="05 AC-7")

        asyncio.run(terminate())
        assert walk.reply(walk.request("run_show", fields))["status"] == "active"
        healed = walk.reply(walk.request("launch_start", fields, request_id=start_id))
        assert (
            healed["decision_id"] == original["decision_id"]
            and healed["run_id"] == fields["run_id"]
        )
        assert healed["already_active"] and healed["workflow"] == "started"
        release.touch()
        wait_for_end(walk, seal)

        async def verify():
            client, identity = await connect_run(walk, seal["run_id"])
            await executions(client, identity, ["TERMINATED", "COMPLETED"])
            await executions(client, identity + "/scan/attempt:1", ["COMPLETED"])
            recorded = await history(walk, seal["run_id"], "ac7")
            children = [
                e.start_child_workflow_execution_initiated_event_attributes.workflow_id
                for e in recorded.events
                if e.HasField("start_child_workflow_execution_initiated_event_attributes")
            ]
            assert identity + "/summarize/attempt:1" in children

        asyncio.run(verify())


def test_ac_8_run_and_units_when_temporal_is_offline(watched_f0):
    walk, seal, *_ = watched_f0
    fields = {"run_id": seal["run_id"]}

    def both():
        return [walk.reply(walk.request(name, fields)) for name in ("run_show", "run_units")]

    before = both()
    stack = stack_module()
    try:
        stack.compose("stop", "temporal")
        assert both() == before
    finally:
        stack.compose("start", "temporal")
        stack.make_temporal_ready(walk.env)
        until = time.monotonic() + 60
        while not walk.reply(walk.request("system_status", {}))["reachable"]["temporal"]:
            assert time.monotonic() < until
            time.sleep(0.5)


def test_ac_7_engine_sdk_recovery_contract():
    from tests.conformance.deep_agents.engine_sdk_cases import verify_engine_sdk

    asyncio.run(verify_engine_sdk())


def test_ac_9_unreachable_join():
    with configured(FIXTURES / "seed_f0"):
        walk = LaunchWalk(MANIFESTS / "f0.yaml", {"topic": "agent SDKs"}, fixture_agent())
        manifest = yaml.safe_load(walk.manifest)
        for rule, reason, pointer in (
            ({"quorum": {"k": 2}}, "quorum_k", "/workflow/stages/summarize/join/quorum/k"),
            (
                {"group": {"members": ["scan"], "threshold": 1, "subjects": ["sdks"]}},
                "group_coverage",
                "/workflow/stages/summarize/join/group/subjects",
            ),
        ):
            manifest["workflow"]["stages"][1]["join"] = rule
            result = walk.reply(
                walk.request("workflow_compose", {}, document=yaml.safe_dump(manifest).encode())
            )
            assert result["outcome"] != "passed"
            # Offline validation's refusals, then the catalog check's when it ran.
            found = [*result["validate"]["refusals"], *(result["check"] or {}).get("refusals", [])]
            refusal = next(f for f in found if f["code"] == "JOIN_UNREACHABLE")
            assert (refusal["reason"], refusal["where"]) == (reason, pointer)
            if reason == "quorum_k":
                assert (
                    refusal["what"]
                    == "Stage `summarize` needs `2` accepted incoming stages and has `1`."
                )
                assert refusal["remedy"]["edit"] == {
                    "op": "replace",
                    "pointer": pointer,
                    "value": 1,
                }
            else:
                assert refusal["remedy"]["edit"] is None


def test_ac_10_ledger_repeats_and_refusals(watched_f0):
    walk, seal, *_ = watched_f0
    run = UUID(seal["run_id"])

    def snapshot():
        with database(walk.env) as conn:
            return [
                conn.execute(query, (run,)).fetchall()
                for query in (
                    "SELECT * FROM mission_control.unit WHERE run_id=%s ORDER BY address",
                    "SELECT * FROM mission_control.unit_attempt WHERE run_id=%s ORDER BY "
                    "address,attempt",
                    "SELECT * FROM mission_control.run_journal WHERE run_id=%s ORDER BY position",
                    "SELECT * FROM mission_control.tick_record WHERE run_id=%s ORDER BY started_at",
                )
            ]

    before = snapshot()
    with database(walk.env) as conn:
        last = conn.execute(
            "SELECT tenant_id,tick_id,loaded_position,work FROM mission_control.tick_record "
            "WHERE run_id=%s ORDER BY started_at DESC LIMIT 1",
            (run,),
        ).fetchone()
        (position,) = conn.execute(
            "SELECT position FROM mission_control.run_head WHERE run_id=%s AND scope=''", (run,)
        ).fetchone()
        saved, digest = conn.execute(
            "SELECT saved_result,result_hash FROM mission_control.unit_attempt WHERE "
            "run_id=%s AND address='scan' AND attempt=1",
            (run,),
        ).fetchone()
    asyncio.run(probe_ledger(walk.env, run, last, position, saved, digest))
    assert before == snapshot()


async def probe_ledger(env, run, last, position, saved, digest):
    import asyncpg

    tenant, tick_id, loaded, work = last
    decider = AsyncpgLoginPool("mc_decider", env["MC_DATABASE_URL_DECIDER"])
    unit = AsyncpgLoginPool("mc_unit", env["MC_DATABASE_URL_UNIT"])
    scope = Scope(TenantId(tenant), "ai-engineer")
    try:
        assert (await reads.tick_reply(decider, scope, tick_id))[0].work == work

        async def apply(identity, head, decisions):
            return await functions.apply_decisions(
                decider, scope, run, "", identity, head, {"decisions": decisions}, [], {}
            )

        assert await apply(tick_id, loaded, []) == {**work, "repeated": True}
        for head, decisions, code, state in (
            (position - 1, [], "HEAD_MOVED", "MC501"),
            (
                position,
                [{"kind": "admit", "address": "summarize", "attempt": 2}],
                "RUN_NOT_ACTIVE",
                "MC502",
            ),
        ):
            with pytest.raises(asyncpg.PostgresError) as ex:
                await apply(uuid4(), head, decisions)
            assert (ex.value.message, ex.value.sqlstate) == (code, state)
        assert (
            await functions.settle_unit_attempt(
                unit, scope, run, "scan", 1, "complete", saved, digest
            )
            is False
        )
        with pytest.raises(asyncpg.PostgresError) as ex:
            await functions.settle_unit_attempt(unit, scope, run, "scan", 1, "fault", saved, digest)
        assert (ex.value.message, ex.value.sqlstate) == ("SETTLEMENT_CONFLICT", "MC509")
        assert await functions.claim_hint(unit, scope, run, "scan") is True
        assert await functions.claim_hint(unit, scope, run, "scan") is False
        missing = UnitRef(tenant, scope.application, run, "no_such_stage", 1)
        ledger = PostgresRunLedger(unit)
        assert not (await ledger.unit_gate(missing)).found
        with pytest.raises(LedgerRefusal, match="UNIT_UNKNOWN"):
            await ledger.unit_plan(missing)
    finally:
        await unit.close()
        await decider.close()


def test_ac_12_fail_fast_stops_the_running_unit(tmp_path, engine_run_ids):
    data = Path(__file__).parent / "data/05-engine/ac-12"
    seed = tmp_path / "seed"
    shutil.copytree(FIXTURES / "seed_f0", seed)
    shutil.copyfile(data / "model/default@1.yaml", seed / "model/default@1.yaml")
    with configured(seed, tmp_path):
        walk = LaunchWalk(data / "ac-12.yaml", {"topic": "agent SDKs"}, fixture_agent())
        seal = launch(walk)
        engine_run_ids.add(UUID(seal["run_id"]))
        run = seal["run_id"]
        fields = {"run_id": run}
        release = tmp_path / "keeper_running.release"
        try:
            until = time.monotonic() + 120
            while not (tmp_path / "keeper_running.reached").exists():
                assert time.monotonic() < until
                time.sleep(0.2)
            wait_for_end(walk, seal, result="failed", accepted=False)
            keeper, refuser = walk.reply(walk.request("run_units", fields))["units"]
            assert (refuser["status"], refuser["held"], refuser["settlement"]) == (
                "rejected",
                False,
                "declined",
            )
            assert (
                keeper["status"],
                keeper["reason"],
                keeper["wait_reason"],
                keeper["settlement"],
            ) == ("cancelled", "fail_fast", None, None)
            assert attempt_row(walk, run, "keeper")[0][1] is None
            with database(walk.env) as conn:
                ticks = conn.execute(
                    "SELECT tick_id,work FROM mission_control.tick_record WHERE run_id=%s "
                    "ORDER BY started_at",
                    (run,),
                ).fetchall()
            assert ["keeper", 1] in ticks[-1][1]["cancel"]
        finally:
            release.touch()
        until = time.monotonic() + 120
        while True:
            keeper = walk.reply(walk.request("run_units", fields))["units"][0]
            assert (keeper["status"], keeper["reason"], keeper["wait_reason"]) == (
                "cancelled",
                "fail_fast",
                None,
            )
            if keeper["settlement"]:
                break
            assert time.monotonic() < until
            time.sleep(1)
        assert (
            keeper["status"],
            keeper["reason"],
            keeper["wait_reason"],
            keeper["settlement"],
        ) == ("cancelled", "fail_fast", None, "stopped")
        (row,) = attempt_row(walk, run, "keeper")
        assert row[2] == "unit" and row[3] and row[3] == row[4]
        final = walk.reply(walk.request("run_show", fields))
        assert (final["status"], final["result"], final["accepted"], final["waiting"]) == (
            "ended",
            "failed",
            False,
            {},
        )
        with database(walk.env) as conn:
            assert (
                conn.execute(
                    "SELECT tick_id,work FROM mission_control.tick_record WHERE run_id=%s "
                    "ORDER BY started_at",
                    (run,),
                ).fetchall()
                == ticks
            )

        async def verify():
            client, identity = await connect_run(walk, run)
            (root,) = await executions(client, identity, ["COMPLETED"])
            child_id = identity + "/keeper/attempt:1"
            (child,) = await executions(client, child_id, ["COMPLETED"])
            assert child.close_time > root.close_time
            recorded = await history(walk, run)
            cancel = "request_cancel_external_workflow_execution_initiated_event_attributes"
            assert child_id in [
                getattr(e, cancel).workflow_execution.workflow_id
                for e in recorded.events
                if e.HasField(cancel)
            ]

        asyncio.run(verify())


def test_ac_11_journal_rebuilds_every_run(engine_run_ids):
    assert len(engine_run_ids) == 9
    asyncio.run(verify_projections(read_env(), engine_run_ids))
