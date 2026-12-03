"""Step 2 engine acceptance walks over the API, installed PostgreSQL and Temporal."""

import asyncio
from uuid import UUID, uuid4

import pytest
import yaml
from tests.acceptance.engine_walk import (
    configured,
    fixture_agent,
    held_run,
    wait_for_end,
)
from tests.acceptance.launch_walk import MANIFESTS, LaunchWalk
from tests.acceptance.test_03_manifest_and_compiler import FIXTURES
from tests.acceptance.test_04_launch import database

from mission_control.adapters.postgres.postgres_run_ledger import PostgresRunLedger
from mission_control.adapters.postgres.scope import AsyncpgLoginPool, Scope
from mission_control.adapters.postgres.wrappers import functions, reads
from mission_control.application.ports.run_ledger_port import LedgerRefusal
from mission_control.domain.engine.unit_wire import UnitRef
from mission_control.domain.surface.edge_types import TenantId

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
    "AC-11",
    "AC-12",
)


@pytest.fixture(scope="module")
def watched_f0():
    with held_run() as (walk, seal, release):
        fields = {"run_id": seal["run_id"]}
        active = walk.reply(walk.request("show_run", fields))
        scan, summary = walk.reply(walk.request("list_units", fields))["units"]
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
    all_units = walk.reply(walk.request("list_units", fields))
    accepted = walk.reply(walk.request("list_units", {**fields, "status": "accepted", "limit": 25}))
    assert accepted == all_units and accepted["next"] is None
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
    missing = walk.request("show_run", {"run_id": str(uuid4())}).json()["refusals"][0]
    assert (missing["code"], missing["kind"], missing["retry_safe"]) == (
        "RUN_NOT_FOUND",
        "fixable",
        False,
    )
    invalid = walk.request("list_units", {**fields, "limit": 7}).json()["refusals"][0]
    assert invalid["code"] == "REQUEST_INVALID"
    assert_run_rows(walk.env, seal)
    from tests.acceptance.engine_histories import assert_histories

    asyncio.run(assert_histories(walk.env, seal["run_id"]))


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
        assert all(w[0] in (["unit_settled"], ["reconcile"]) for w in ticks[1:])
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
        ).fetchone() == ("scheduler@1",)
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


def test_ac_4_declared_ceiling():
    with held_run(ceiling=True) as (walk, seal, release):
        fields = {"run_id": seal["run_id"]}
        left, right = walk.reply(walk.request("list_units", fields))["units"]
        assert (right["address"], right["status"]) == ("right", "running")
        assert (
            left["address"],
            left["status"],
            left["wait_reason"],
            left["wait_detail"],
            left["release_result"],
        ) == ("left", "ready", "declared_cap", "max_sessions", "release")
        assert walk.reply(walk.request("show_run", fields))["waiting"]["declared_cap"] == 1
        release.touch()
        wait_for_end(walk, seal)
        left, right = walk.reply(walk.request("list_units", fields))["units"]
        assert left["status"] == right["status"] == "accepted"
        assert left["admitted_at"] >= right["decided_at"]


def test_ac_9_unreachable_join():
    with configured(FIXTURES / "seed_f0"):
        walk = LaunchWalk(MANIFESTS / "f0.yaml", {"topic": "agent SDKs"}, fixture_agent())
        manifest = yaml.safe_load(walk.manifest)
        for rule, reason, pointer in (
            ({"quorum": {"k": 2}}, "quorum_k", "/workflow/stages/summarize/join/quorum/k"),
            (
                {"group": {"members": ["scan"], "threshold": 1, "subjects": ["sdks"]}},
                "not_built",
                "/workflow/stages/summarize/join",
            ),
        ):
            manifest["workflow"]["stages"][1]["join"] = rule
            result = walk.reply(
                walk.request("check", {}, document=yaml.safe_dump(manifest).encode())
            )
            assert result["outcome"] != "passed"
            refusal = next(f for f in result["refusals"] if f["code"] == "JOIN_UNREACHABLE")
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
