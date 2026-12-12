"""04 AC-1 through start and AC-8 recovery on the local PostgreSQL and Temporal stack."""

import asyncio
import json
import re
from datetime import datetime
from pathlib import Path
from uuid import UUID, uuid4, uuid5

import httpx
import pytest
import yaml
from psycopg.rows import dict_row
from temporalio.client import Client
from tests.acceptance.launch_sql_parity import assert_started_rows
from tests.acceptance.launch_walk import MANIFESTS, LaunchWalk, install
from tests.acceptance.test_01_architecture import stack_module
from tests.acceptance.test_03_manifest_and_compiler import FIXTURES, restart
from tests.acceptance.test_04_launch import database, refused

from mission_control.domain.engine.canonical_json import hash_bytes, hash_canonical, write_canonical
from mission_control.domain.engine.temporal_names import derive_run_workflow_id

SECTIONS = (
    "changed",
    "brief",
    "stages",
    "leaves",
    "budget_and_forecast",
    "rules_and_hooks",
    "schedule",
    "hash",
)


def test_f1_six_stage_launch():
    """Replay the first proof with the disposable installation's two credentials."""
    try:
        restart(FIXTURES / "seed_f1")
        minted = install("--mint", "--agent", "f1-proof")
        assert minted.returncode == 0, minted.stderr
        walk = LaunchWalk(
            MANIFESTS / "f1.yaml",
            {
                "topic": "Agent SDK landscape",
                "scope": {"deep": True, "depth": 3, "vendors": ["acme"]},
            },
            "f1-proof",
        )
        seal = walk.submit()
        fields = {"run_id": seal["run_id"]}
        assert walk.reply(walk.request("run_show", fields))["status"] == "pending"
        plan = walk.reply(walk.request("launch_plan", fields))
        assert plan["plan_hash"] == seal["plan_hash"] and len(plan["stages"]) == 6
        walk.reply(walk.request("launch_approve", walk.decision(seal), owner=True))
        request_id = uuid4().hex
        started = walk.reply(walk.request("launch_start", fields, request_id=request_id))
        assert started["workflow"] == "started" and started["decision_kind"] == "person"
        assert_started_rows(walk, seal, started, request_id)
        active = walk.reply(walk.request("run_show", fields))
        assert active["status"] == "active" and active["started_at"]
    finally:
        restart()


@pytest.fixture(scope="module")
def launch():
    try:
        restart(FIXTURES / "seed_f0")
        minted = install("--mint", "--agent", "heal-mcb")
        assert minted.returncode == 0, minted.stderr
        yield LaunchWalk(MANIFESTS / "f0.yaml", {"topic": "agent SDKs"}, "heal-mcb")
    finally:
        restart()


def test_person_launch_through_start(launch):
    person_launch(launch)


def person_launch(walk):
    seed = yaml.safe_load(Path(walk.env["MC_INSTALLATION_FILE"]).read_bytes())
    tenant = UUID(seed["tenant"]["id"])
    owner = seed["owner"]["principal"]
    ids = {op: uuid4().hex for op in ("launch_submit", "launch_approve", "launch_start")}
    seal = walk.submit(ids["launch_submit"])
    run, approval = seal["run_id"], seal["approval_id"]
    assert run == str(uuid5(tenant, "run/" + ids["launch_submit"]))
    assert approval == str(uuid5(tenant, "approval/" + ids["launch_submit"]))
    assert seal["approval_state"] == "pending" and "stages" not in seal and "plan" not in seal
    assert seal["link"] == f"{walk.url}/approvals/{approval}"
    assert re.fullmatch(r"[0-9A-HJKMNP-TV-Z]{8}", seal["short_code"])
    assert [row["kind"] for row in seal["changed"]] == [
        "keys",
        "hosts",
        "effects",
        "publication_targets",
        "providers_and_models",
        "budget",
        "data_class",
    ]
    assert all(row["result"] == "wider" and row["first_approval"] for row in seal["changed"])
    fields = {"run_id": run}
    plan = walk.reply(walk.request("launch_plan", fields))
    assert tuple(key for key in plan if key in SECTIONS) == SECTIONS
    sections = {name: plan[name] for name in SECTIONS}
    assert list(map(len, sections.values())) == [7, 0, 2, 0, 0, 0, 0, 1]
    assert seal["plan_lines"] == {name: len(lines) for name, lines in sections.items()}
    assert plan["changed"] == seal["changed"]
    assert [s["address"] for s in plan["stages"]] == ["scan", "summarize"]
    for stage in plan["stages"]:
        assert (
            stage["provider"].startswith("provider:deep_agents@")
            and stage["model"] == "model:default@1"
        )
        assert stage["new"] == ["provider", "model"]
    document = sections | {"configuration_hash": seal["configuration_hash"], "renderer_version": 1}
    assert hash_canonical(document) == seal["plan_hash"] == plan["plan_hash"]
    assert plan["size"] == sum(
        len(write_canonical(line).decode()) for lines in sections.values() for line in lines
    )
    assert plan["size"] <= 8000 and plan["left_out"] == []
    selected = walk.reply(walk.request("launch_plan", fields | {"sections": ["changed"]}))
    assert selected["changed"] == plan["changed"] and all(
        selected.get(k) is None for k in SECTIONS[1:]
    )
    view = walk.reply(walk.request("launch_approval", {"approval_id": approval}))
    assert (view["state"], view["link"], view["short_code"]) == (
        "pending",
        seal["link"],
        seal["short_code"],
    )
    assert httpx.get(view["link"]).status_code == 404
    assert (
        walk.reply(walk.request("launch_approval", {"approval_id": approval}))["state"] == "pending"
    )
    answer = walk.reply(
        walk.request(
            "launch_approve", walk.decision(seal), owner=True, request_id=ids["launch_approve"]
        )
    )
    assert answer["state"] == "approved"
    lapse = datetime.fromisoformat(answer["lapses_at"]) - datetime.fromisoformat(
        answer["answered_at"]
    )
    assert abs(lapse.total_seconds() - 86400) <= 60
    start = walk.reply(walk.request("launch_start", fields, request_id=ids["launch_start"]))
    assert (
        start["decision_kind"],
        start["sponsor"],
        start["already_active"],
        start["workflow"],
    ) == ("person", owner, False, "started")
    assert walk.reply(walk.request("run_show", fields))["started_at"]
    assert_started_rows(walk, seal, start, ids["launch_start"])
    assert_configuration(walk, seal, owner)
    assert_journal_and_audit(walk, seal, start, ids, tenant, owner)
    return seal


def assert_configuration(walk, seal, owner):
    run = seal["run_id"]
    with database(walk.env) as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT * FROM mission_control.effective_run_configuration WHERE run_id=%s", (run,)
        )
        (config,) = cur.fetchall()
        assert str(config["workflow_id"]) == seal["workflow_id"] == walk.checked["workflow_id"]
        cur.execute(
            "SELECT owner_id FROM mission_control.workflow WHERE id=%s", (seal["workflow_id"],)
        )
        assert str(cur.fetchone()["owner_id"]) == owner
        assert (
            config["hash"]
            == seal["configuration_hash"]
            == hash_canonical(
                {key: config[key] for key in ("version", "stable_hash", "per_run_hash")}
            )
        )
        assert all(
            re.fullmatch("sha256:[0-9a-f]{64}", config[k])
            for k in ("stable_hash", "per_run_hash", "document_hash")
        )
        assert config["plan_hash"] == seal["plan_hash"] and config["renderer_version"] == 1
        assert hash_bytes(config["graph"].encode()) == config["graph_hash"]
        assert json.loads(config["graph"]) and set(config["stage_configurations"]) == {
            "scan",
            "summarize",
        }
        topic = walk.inputs["topic"].encode()
        assert config["inputs"] == [
            {
                "name": "topic",
                "hash": hash_bytes(topic),
                "size": len(topic),
                "media_type": "text/plain; charset=utf-8",
            }
        ]
        assert [
            config[k]
            for k in (
                "scheduler",
                "scope_width",
                "silence_bound_s",
                "reconcile_interval_s",
                "admission_batch",
                "fairness",
            )
        ] == ["scheduler@1", 200, 180, 300, 100, "by_address"]
        expected = {
            config["document_hash"],
            config["compile_product_hash"],
            config["plan_hash"],
            *config["stage_configurations"].values(),
            hash_bytes(topic),
        }
        assert set(config["blobs"]) == expected
        cur.execute(
            """SELECT b.hash, b.state FROM mission_control.blob b JOIN mission_control.blob_use u
            USING (tenant_id, hash) WHERE u.holder='effective_run_configuration'
            AND u.holder_id=%s""",
            (run,),
        )
        assert {r["hash"]: r["state"] for r in cur.fetchall()} == dict.fromkeys(expected, "present")
        cur.execute(
            "SELECT approvals, required, state FROM mission_control.approval WHERE id=%s",
            (seal["approval_id"],),
        )
        (approval,) = cur.fetchall()
        (entry,) = approval["approvals"]
        assert approval["required"] == {"1": 1} and approval["state"] == "used"
        assert [
            entry[k]
            for k in ("principal", "answer", "configuration_hash", "plan_hash", "renderer_version")
        ] == [owner, "yes", config["hash"], config["plan_hash"], 1]
        cur.execute(
            "SELECT status, parent_run_id, root_run_id FROM mission_control.run WHERE id=%s", (run,)
        )
        (row,) = cur.fetchall()
        assert row["status"] in {"active", "ended"}
        assert (row["parent_run_id"], str(row["root_run_id"])) == (None, run)


def assert_journal_and_audit(walk, seal, start, ids, tenant, owner):
    run = seal["run_id"]
    decision = start["decision_id"]
    with database(walk.env) as conn:
        assert conn.execute(
            "SELECT configuration_hash FROM mission_control.launch_decision "
            "WHERE run_id=%s AND id=%s",
            (run, decision),
        ).fetchall() == [(seal["configuration_hash"],)]
        assert conn.execute(
            "SELECT kind FROM mission_control.principal WHERE id=%s", (run,)
        ).fetchall() == [("run",)]
        events = conn.execute(
            "SELECT event_type, body FROM mission_control.run_journal "
            "WHERE run_id=%s AND kind='event' AND event_type IN "
            "('launch.waiting','launch.decided','run.started') ORDER BY position",
            (run,),
        ).fetchall()
        assert [(kind, body["ids"]) for kind, body in events] == [
            ("launch.waiting", {"approval": seal["approval_id"]}),
            ("launch.decided", {"launch_decision": decision, "approval": seal["approval_id"]}),
            ("run.started", {"launch_decision": decision}),
        ]
        for operation, outcome in (
            ("launch_submit", "sealed"),
            ("launch_approve", "approved"),
            ("launch_start", "started"),
        ):
            rid = ids[operation]
            (audit,) = conn.execute(
                "SELECT id, subject_id, actor_chain, authority, outcome, inputs "
                "FROM mission_control.audit_row WHERE operation=%s AND request_id=%s",
                (operation, rid),
            ).fetchall()
            row_id, subject, actors, authority, recorded, inputs = audit
            (actor,) = actors
            assert row_id == uuid5(tenant, f"audit/{operation}/{rid}")
            assert str(subject) == owner and authority == {"grant": "owner"} and recorded == outcome
            assert (actor["kind"], actor["principal"]) == (
                ("person", owner)
                if operation == "launch_approve"
                else ("agent", str(uuid5(tenant, "agent:heal-mcb")))
            )
            if operation == "launch_submit":
                assert inputs["manifest"] == {
                    "bytes": len(walk.manifest),
                    "hash": hash_bytes(walk.manifest),
                }


def test_recorded_start_recovers_after_temporal_returns(launch):
    heal_recorded_start(launch)


def heal_recorded_start(walk):
    seal = walk.submit()
    walk.reply(walk.request("launch_approve", walk.decision(seal), owner=True))
    fields = {"run_id": seal["run_id"]}
    rid = uuid4().hex
    stack = stack_module()
    try:
        stack.compose("stop", "temporal")
        failure = refused(
            walk.request("launch_start", fields, request_id=rid),
            503,
            "SERVICE_UNAVAILABLE",
            "temporal",
        )
        assert failure["retry_safe"]
        assert walk.reply(walk.request("run_show", fields))["status"] == "active"
    finally:
        stack.compose("start", "temporal")
        stack.make_temporal_ready(walk.env)
    healed = walk.reply(walk.request("launch_start", fields, request_id=rid))
    repeated = walk.reply(walk.request("launch_start", fields, request_id=rid))
    assert healed["already_active"] and healed["workflow"] == "started"
    assert repeated == healed | {"workflow": "already_started"}
    assert_started_rows(walk, seal, healed, rid)
    with database(walk.env) as conn:
        assert conn.execute(
            "SELECT kind FROM mission_control.principal WHERE id=%s", (seal["run_id"],)
        ).fetchall() == [("run",)]

    tenant = yaml.safe_load(Path(walk.env["MC_INSTALLATION_FILE"]).read_bytes())["tenant"]

    async def verify_execution():
        name = derive_run_workflow_id(
            walk.env["MC_INSTALLATION"], tenant["application"], UUID(seal["run_id"])
        )
        client = await Client.connect(
            walk.env["MC_TEMPORAL_ADDRESS"], namespace=walk.env["MC_TEMPORAL_NAMESPACE"]
        )
        for _ in range(40):
            executions = [
                row async for row in client.list_workflows(query=f"WorkflowId = '{name}'")
            ]
            if executions:
                assert len(executions) == 1
                return
            await asyncio.sleep(0.25)
        pytest.fail("The healed run is absent from Temporal visibility")

    asyncio.run(verify_execution())
    return seal
