"""Disposable upgrade / launch integration test. Uses invented identities and database fixtures."""

import hashlib
import json
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from psycopg.types.json import Jsonb

from mission_control_db_contract.disposable import disposable_database
from mission_control_db_contract.install import install_from
from mission_control_db_contract.upgrade import TARGET, find_versions_folder, upgrade


@pytest.mark.parametrize("working", [False, True])
def test_launch_delegation(working: bool) -> None:
    """Exercise the retained patch path and fresh working schema on isolated PostgreSQL."""
    versions = find_versions_folder()
    tenant, person, agent, other, key = [uuid4() for _ in range(5)]
    op = "access_launch_delegation"
    ops = ["access_request", "launch_start", "launch_submit"]
    grant = Jsonb({"grant": "scoped", "operations": ops})

    def chain(actor: UUID) -> Jsonb:
        return Jsonb([{"kind": "agent", "principal": str(actor)}])

    def seal(actor: UUID = agent, **extra: object) -> UUID:
        wf, r = uuid4(), uuid4()
        g = json.dumps(dict(order=["stage"], stages={"stage": {"kind": "agent"}}, **extra))
        h = "sha256:" + hashlib.sha256(g.encode()).hexdigest()
        q("insert into workflow(id,tenant_id,owner_id) values(%s,%s,%s)", (wf, tenant, person))
        q(
            """insert into effective_run_configuration
            values (%s,%s,%s,'1.0',%s,%s,%s,%s,%s,1,%s,%s,%s,%s,%s,null,
        'test',1,1,1,1,'by_address',%s,%s,'[]',%s,clock_timestamp(),%s)""",
            (
                r,
                tenant,
                wf,
                h,
                h,
                h,
                h,
                h,
                h,
                h,
                uuid4(),
                h,
                h,
                g,
                Jsonb({"stage": h}),
                [h],
                person,
            ),
        )
        q("select create_pending_run(%s,%s,%s,null,%s)", (r, wf, h, r))
        q(
            """insert into approval(id,tenant_id,kind,state,workflow_id,run_id,
            configuration_hash,plan_hash,renderer_version,short_code,
            opened_by,lapses_at,required,approvals,request_id)
          values(%s,%s,'one_start','pending',%s,%s,%s,%s,1,%s,%s,
            now()+interval '1 day','{"1":1}','[]',%s)""",
            (uuid4(), tenant, wf, r, h, h, r.hex[:10].upper(), person, r.hex),
        )
        q(
            "select write_audit_row(%s,'launch_submit',%s,%s,%s,%s,"
            "null,null,null,'sealed',%s,null)",
            (
                uuid4(),
                r.hex,
                person,
                chain(actor),
                grant,
                Jsonb({"workflow_id": str(wf), "lock_hash": h}),
            ),
        )
        return r

    def start(r: UUID, actor: UUID = agent) -> dict[str, Any]:
        return q(
            "select start_run(%s,%s,'launch_start',%s,%s,%s,%s,%s)",
            (r, uuid4(), uuid4(), person, chain(actor), grant, uuid4().hex),
        ).fetchone()[0]

    def denied(r: UUID, why: str, actor: UUID = agent) -> None:
        with pytest.raises(psycopg.Error) as caught, db.transaction():
            start(r, actor)
        assert caught.value.sqlstate == "MC400", why
        assert caught.value.diag.message_primary == "APPROVAL_REQUIRED", why

    def act(
        version: int, revoke: bool = False, signed: bool = True, creator: UUID = agent
    ) -> Callable[[], Any]:
        fields = Jsonb(
            {
                "agent": str(agent),
                "agent_name": "test",
                "expected_version": version,
                "action": "revoke" if revoke else "allow_new_uncapped_paid_runs_for_24_hours",
            }
        )
        aid = uuid4()
        q(
            "insert into person_page_act(tenant_id,id,person,creator,"
            "request_id,operation,fields,passkey) values(%s,%s,%s,%s,%s,%s,%s,%s)",
            (tenant, aid, person, creator, aid.hex, op, fields, key if signed else None),
        )
        return lambda: q(
            "select set_launch_delegation(%s,%s,%s,%s,%s)", (person, aid, key, op, fields)
        ).fetchone()[0]

    with disposable_database(Path.cwd()) as db:
        if working:
            assert install_from(db, {}, versions.parent / "generated", TARGET) == "installed"
        else:
            assert install_from(db, {}, versions / "2.1.8", "2.1.8") == "installed"
        q = db.execute
        q("set search_path=mission_control,public")
        q("select set_config('mc.tenant_id',%s,false)", (str(tenant),))
        q("insert into tenant(id,application,slug) values(%s,'test','test')", (tenant,))
        for pid, kind, name, allowed in [
            (person, "person", "sponsor", [*ops, op, "launch_approve"]),
            (agent, "agent", "agent:test", ops),
            (other, "agent", "agent:other", ops),
        ]:
            q(
                "insert into principal(id,tenant_id,kind,issuer,issuer_subject,"
                "operations,written_by) values(%s,%s,%s,'test',%s,%s,'installer')",
                (pid, tenant, kind, name, allowed),
            )
        q(
            "insert into person_passkey(tenant_id,id,person,credential,public_key,"
            "counter) values(%s,%s,%s,'fixture','fixture',0)",
            (tenant, key, person),
        )
        old = seal()
        if not working:
            assert upgrade(db) == "upgraded"
        assert upgrade(db) == "unchanged"
        assert q("select contract_version()").fetchone()[0] == TARGET
        old_ops = [*ops, op, "launch_approve"]
        new_ops = sorted(old_ops)
        for before, after, want in [
            (old_ops, new_ops, "updated"),
            (old_ops, new_ops, "unchanged"),
            (old_ops, [*new_ops, "z"], "conflict"),
            (new_ops, [*new_ops, "z", "z"], "unavailable"),
        ]:
            assert q(
                "select update_person_operations(%s,%s,%s,%s)", (tenant, person, before, after)
            ).fetchone() == (want,)
        print("person grant update, repeat, stale and duplicate refusals passed")
        # Migration is installer-only and does not make the old seal observable.
        q("update principal set catalog_items='{}' where tenant_id=%s", (tenant,))
        enable = "select enable_agent_subscription(%s,%s,%s,%s)"
        assert q(enable, (tenant, person, agent, ops)).fetchone() == ("unavailable",)
        assert q(
            "select update_person_operations(%s,%s,%s,%s)",
            (tenant, person, new_ops, sorted([*new_ops, "run_subscription"])),
        ).fetchone() == ("updated",)
        assert q(enable, (uuid4(), person, agent, ops)).fetchone() == ("unavailable",)
        assert q(enable, (tenant, other, agent, ops)).fetchone() == ("unavailable",)
        assert q(enable, (tenant, person, agent, ops[:-1])).fetchone() == ("conflict",)
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            q("set local role mc_api")
            q(enable, (tenant, person, agent, ops))
        for expected in ("updated", "unchanged"):
            assert q(enable, (tenant, person, agent, ops)).fetchone() == (expected,)
        assert q("select count(*) from agent_subscription_revision").fetchone() == (1,)
        extend = "select extend_agent_catalog(%s,%s,%s,%s,%s)"
        profiles = ["agent_profile:reader"]
        assert q(extend, (tenant, person, agent, [], profiles)).fetchone() == ("unavailable",)
        q("update principal set catalog_items=%s where id=%s", ([*profiles, "model:test"], person))
        for subject, items in [(other, profiles), (agent, ["model:test"]), (agent, profiles * 2)]:
            assert q(extend, (tenant, person, subject, [], items)).fetchone() == ("unavailable",)
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            q("set local role mc_api")
            q(extend, (tenant, person, agent, [], profiles))
        for expected in ("updated", "unchanged"):
            assert q(extend, (tenant, person, agent, [], profiles)).fetchone() == (expected,)
        assert q(extend, (tenant, person, agent, [], [])).fetchone() == ("conflict",)
        assert q("select count(*) from agent_catalog_revision").fetchone() == (1,)
        assert q(
            "select steering_authorized(%s,%s,'run_subscription')", (old, agent)
        ).fetchone() == (False,)
        denied(old, "no grant")
        assert act(0, signed=False)() is None and act(0, creator=other)() is None
        sign = act(0)
        receipt = sign()
        assert receipt["state"] == "enabled" and receipt == sign()
        assert datetime.fromisoformat(receipt["expires_at"]) - datetime.fromisoformat(
            receipt["signed_at"]
        ) == timedelta(hours=24)
        denied(old, "old seal")
        denied(seal(other), "other seal")
        denied(seal(), "other actor", other)
        denied(seal(exports=[{"publish": ["example"]}]), "publication")
        denied(seal(ceilings={"run_usd_micros": 1}), "different budget terms")
        for _i in range(2):
            r = seal()
            result = start(r)
            assert (
                result["decision_kind"] == "policy"
                and not result["repeated"]
                and start(r)["repeated"]
            )
            assert q("select state,answer from approval where run_id=%s", (r,)).fetchone() == (
                "lapsed",
                None,
            )
            assert q("select count(*) from run_money_account where run_id=%s", (r,)).fetchone() == (
                0,
            )
            assert q(
                "select policy_version from audit_row where decision_id=%s",
                (result["decision_id"],),
            ).fetchone() == (1,)
        assert act(0)()["state"] == "conflict"
        pending = seal()
        with db.transaction(force_rollback=True):
            q("update launch_policy_rule set written_at=clock_timestamp()-interval '24 hours'")
            denied(pending, "expired")
        assert act(1, True)()["state"] == "revoked"
        assert sign() == receipt
        denied(pending, "revoked despite replay")
        assert q("select count(*) from run where status='active'").fetchone() == (2,)
