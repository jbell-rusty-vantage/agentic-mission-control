"""04 AC-12. Compare the approval machines with PostgreSQL on the real local stack."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID, uuid4

import asyncpg
import pytest
import yaml

from mission_control.adapters.postgres.scope import AsyncpgLoginPool, Scope
from mission_control.adapters.postgres.wrappers import functions, reads
from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.launch.approval_states import effective_state, start_refusal
from mission_control.domain.launch.launch_types import (
    Answer,
    ApprovalFacts,
    ApprovalId,
    ApprovalKind,
    ApprovalState,
)
from mission_control.domain.surface.edge_types import TenantId


class ParityWalk(Protocol):
    env: Mapping[str, str]

    def submit(self) -> dict[str, Any]: ...


def run_sql_parity(walk: ParityWalk) -> None:
    submitted = walk.submit()
    asyncio.run(_parity(walk.env, submitted))


@asynccontextmanager
async def _owner(pool: AsyncpgLoginPool, scope: Scope) -> AsyncIterator[asyncpg.Connection]:
    async with pool.acquire() as connection, connection.transaction():
        await connection.execute("SET LOCAL ROLE mc_owner")
        await connection.execute("SELECT set_config('mc.tenant_id', $1, true)", str(scope.tenant))
        yield connection


async def _refused(
    operation: Awaitable[Any], state: str, code: str, reason: str | None = None
) -> None:
    with pytest.raises(asyncpg.PostgresError) as raised:
        await operation
    assert (getattr(raised.value, "sqlstate", None), getattr(raised.value, "message", None)) == (
        state,
        code,
    )
    assert json.loads(getattr(raised.value, "detail", "{}")).get("reason") == reason


async def _states(pool: AsyncpgLoginPool, scope: Scope, at: datetime) -> None:
    kinds: dict[ApprovalKind, tuple[ApprovalState, ...]] = {
        "one_start": ("pending", "approved", "used", "lapsed", "revoked"),
        "standing": ("pending", "active", "lapsed", "revoked"),
    }
    for kind, states in kinds.items():
        for state in states:
            for offset in (-1, 0, 1, 86400):
                now = at + timedelta(seconds=offset)
                actual = await functions.approval_effective_state(pool, scope, kind, state, at, now)
                assert actual == effective_state(kind, state, at, now)


async def _snapshot(admin: AsyncpgLoginPool, scope: Scope, run: UUID) -> Any:
    async with _owner(admin, scope) as connection:
        return await connection.fetchrow(
            """
            SELECT to_jsonb(r) AS run,
                   (SELECT jsonb_agg(to_jsonb(a)) FROM mission_control.approval a
                     WHERE a.run_id=r.id) AS approvals,
                   (SELECT count(*) FROM mission_control.audit_row) AS audits,
                   (SELECT count(*) FROM mission_control.launch_decision d
                     WHERE d.run_id=r.id) AS decisions,
                   (SELECT count(*) FROM mission_control.run_journal j
                     WHERE j.run_id=r.id) AS journal,
                   (SELECT count(*) FROM mission_control.unit u WHERE u.run_id=r.id) AS units
              FROM mission_control.run r WHERE r.id=$1
        """,
            run,
        )


async def _parity(env: Mapping[str, str], submitted: Mapping[str, Any]) -> None:
    installed = yaml.safe_load(
        await asyncio.to_thread(Path(env["MC_INSTALLATION_FILE"]).read_text, "utf-8")
    )
    tenant = installed["tenant"]
    scope = Scope(TenantId(UUID(tenant["id"])), tenant["application"])
    person = UUID(installed["owner"]["principal"])
    approval = ApprovalId(UUID(str(submitted["approval_id"])))
    run = UUID(str(submitted["run_id"]))
    pool = AsyncpgLoginPool("mc_api", env["MC_DATABASE_URL_API"])
    admin = AsyncpgLoginPool("mc_owner", env["MC_DATABASE_URL_ADMIN"])
    at = datetime.now(UTC)
    past, future = at - timedelta(seconds=1), at + timedelta(days=1)
    initial = None
    try:
        await _states(pool, scope, at)
        async with _owner(admin, scope) as connection:
            seal = await connection.fetchrow(
                "SELECT * FROM mission_control.effective_run_configuration WHERE run_id=$1", run
            )
            initial = await connection.fetchrow(
                "SELECT * FROM mission_control.approval WHERE id=$1 AND state='pending'", approval
            )
        assert seal and initial
        digest = Hash(seal["hash"])
        different = Hash("sha256:" + "0" * 64)
        assert digest != different

        def audit(operation: str) -> tuple[str, UUID, UUID, Any, Any, str]:
            return (
                operation,
                uuid4(),
                person,
                [{"kind": "person", "principal": str(person)}],
                {"grant": "owner"},
                str(uuid4()),
            )

        def approve(lapse: datetime) -> Awaitable[Any]:
            return functions.record_approval(
                pool,
                scope,
                approval,
                "yes",
                digest,
                seal["plan_hash"],
                seal["renderer_version"],
                lapse,
                *audit("launch_approve"),
            )

        for lapse in (past, at + timedelta(days=367)):
            before = await _snapshot(admin, scope, run)
            await _refused(approve(lapse), "MC499", "lapses_at_too_late")
            new_run = uuid4()
            new_seal = functions.seal_configuration(
                pool,
                scope,
                new_run,
                uuid4(),
                "B0VNDS",
                seal["workflow_id"],
                seal["sealed_by"],
                seal["version"],
                digest,
                seal["stable_hash"],
                seal["per_run_hash"],
                seal["document_hash"],
                seal["plan_hash"],
                seal["renderer_version"],
                seal["manifest_hash"],
                seal["lock_hash"],
                seal["check_result_id"],
                seal["graph_hash"],
                seal["compile_product_hash"],
                seal["forecast_hash"],
                seal["scheduler"],
                seal["scope_width"],
                seal["silence_bound_s"],
                seal["reconcile_interval_s"],
                seal["admission_batch"],
                seal["fairness"],
                seal["blobs"],
                None,
                new_run,
                seal["graph"],
                seal["stage_configurations"],
                seal["inputs"],
                lapse,
                *audit("launch_submit"),
                {},
            )
            await _refused(new_seal, "MC499", "lapses_at_too_late")
            assert not await reads.launch_view(pool, scope, new_run)
            assert await _snapshot(admin, scope, run) == before

        cases: tuple[tuple[ApprovalState, Answer | None, Hash, datetime], ...] = (
            ("pending", None, digest, future),
            ("pending", None, digest, past),
            ("approved", "yes", digest, past),
            ("revoked", "no", digest, future),
            ("revoked", "yes", digest, future),
            ("revoked", None, digest, future),
            ("used", "yes", digest, future),
            ("approved", "yes", different, future),
            ("approved", "yes", different, past),
        )
        for state, answer, named, lapse in cases:
            async with _owner(admin, scope) as connection:
                await connection.execute(
                    """
                    UPDATE mission_control.approval
                    SET state=$2, answer=$3, configuration_hash=$4,
                        lapses_at=$5, answered_at=CASE WHEN $3::text IS NOT NULL THEN now() END,
                        answered_by=CASE WHEN $3::text IS NOT NULL THEN $6::uuid END,
                        used_at=CASE WHEN $2='used' THEN now() END,
                        revoked_at=CASE WHEN $2='revoked' THEN now() END,
                        revoked_by=CASE WHEN $2='revoked' THEN $6::uuid END WHERE id=$1
                """,
                    approval,
                    state,
                    answer,
                    named,
                    lapse,
                    person,
                )
            facts = ApprovalFacts(approval, state, lapse, named, answer)
            expected = start_refusal(facts, digest, at)
            assert expected
            before = await _snapshot(admin, scope, run)
            await _refused(
                functions.start_run(pool, scope, run, uuid4(), *audit("launch_start")),
                "MC400",
                *expected,
            )
            if state == "pending" and lapse == past:
                await _refused(approve(future), "MC400", "APPROVAL_LAPSED", "unanswered")
            assert before["run"]["status"] == "pending"
            assert await _snapshot(admin, scope, run) == before

        async with _owner(admin, scope) as connection:
            await connection.execute(
                """
                UPDATE mission_control.approval SET kind='standing', state='pending',
                    run_id=NULL, stable_hash=configuration_hash, configuration_hash=NULL WHERE id=$1
            """,
                approval,
            )
        expected = start_refusal(None, digest, at)
        assert expected
        before = await _snapshot(admin, scope, run)
        await _refused(
            functions.start_run(pool, scope, run, uuid4(), *audit("launch_start")),
            "MC400",
            *expected,
        )
        assert await _snapshot(admin, scope, run) == before
    finally:
        if initial:
            async with _owner(admin, scope) as connection:
                await connection.execute(
                    """
                    UPDATE mission_control.approval SET
                        kind='one_start', state='pending', run_id=$2,
                        configuration_hash=$3, stable_hash=NULL, lapses_at=$4, answer=NULL,
                        answered_at=NULL, answered_by=NULL, used_at=NULL,
                        revoked_at=NULL, revoked_by=NULL
                    WHERE id=$1
                """,
                    approval,
                    run,
                    initial["configuration_hash"],
                    initial["lapses_at"],
                )
        await admin.close()
        await pool.close()


def _proof_scope(env: Mapping[str, str]) -> Scope:
    tenant = yaml.safe_load(Path(env["MC_INSTALLATION_FILE"]).read_text("utf-8"))["tenant"]
    return Scope(TenantId(UUID(tenant["id"])), tenant["application"])


def assert_revoked_rows(walk: ParityWalk, declined: dict, revoked: dict) -> None:
    async def check(admin: AsyncpgLoginPool, scope: Scope) -> None:
        async with _owner(admin, scope) as db:
            for reply in (declined, revoked):
                assert (
                    await db.fetchval(
                        "SELECT status FROM mission_control.run WHERE id=$1",
                        UUID(reply["run_id"]),
                    )
                    == "pending"
                )
            events = await db.fetch(
                """
                SELECT event_type, body->'ids'->>'approval' AS approval_id, position
                FROM mission_control.run_journal WHERE run_id=$1 AND kind='event'
                ORDER BY position
            """,
                UUID(revoked["run_id"]),
            )
            assert [(e["event_type"], e["approval_id"]) for e in events] == [
                ("launch.waiting", revoked["approval_id"]),
                ("approval.revoked", revoked["approval_id"]),
            ]
            assert events[0]["position"] < events[1]["position"]

    _read_proof(walk, check)


def assert_started_rows(
    walk: ParityWalk, seal: dict, start_reply: dict, winning_request_id: str
) -> None:
    async def check(admin: AsyncpgLoginPool, scope: Scope) -> None:
        async with _owner(admin, scope) as db:
            run, decision = UUID(seal["run_id"]), UUID(start_reply["decision_id"])
            decisions = await db.fetch(
                """
                SELECT id, request_id, sponsor_id, kind FROM mission_control.launch_decision
                WHERE run_id=$1
            """,
                run,
            )
            assert [tuple(d.values()) for d in decisions] == [
                (decision, winning_request_id, UUID(start_reply["sponsor"]), "person")
            ]
            approvals = await db.fetch(
                """
                SELECT id, state, used_at FROM mission_control.approval WHERE run_id=$1
            """,
                run,
            )
            assert len(approvals) == 1
            assert approvals[0]["id"] == UUID(seal["approval_id"])
            assert approvals[0]["state"] == "used" and approvals[0]["used_at"] is not None
            audits = await db.fetch(
                """
                SELECT request_id, decision_id FROM mission_control.audit_row
                WHERE operation='launch_start' AND inputs->>'run_id'=$1
            """,
                str(run),
            )
            assert [tuple(a.values()) for a in audits] == [(winning_request_id, decision)]

    _read_proof(walk, check)


def assert_submitted_rows(walk: ParityWalk, first: dict, second: dict) -> None:
    async def check(admin: AsyncpgLoginPool, scope: Scope) -> None:
        async with _owner(admin, scope) as db:
            for reply in (first, second):
                rows = await db.fetch(
                    """
                    SELECT c.hash, a.id, a.request_id
                    FROM mission_control.effective_run_configuration c
                    JOIN mission_control.approval a ON a.run_id=c.run_id WHERE c.run_id=$1
                """,
                    UUID(reply["run_id"]),
                )
                assert len(rows) == 1
                assert rows[0]["hash"] == reply["configuration_hash"]
                assert rows[0]["id"] == UUID(reply["approval_id"])
                assert (
                    await db.fetchval(
                        """
                    SELECT count(*) FROM mission_control.audit_row
                    WHERE operation='launch_submit' AND outcome='sealed' AND request_id=$1
                """,
                        rows[0]["request_id"],
                    )
                    == 1
                )

    _read_proof(walk, check)


def _read_proof(
    walk: ParityWalk, check: Callable[[AsyncpgLoginPool, Scope], Awaitable[None]]
) -> None:
    scope = _proof_scope(walk.env)

    async def read() -> None:
        admin = AsyncpgLoginPool("mc_owner", walk.env["MC_DATABASE_URL_ADMIN"])
        try:
            await check(admin, scope)
        finally:
            await admin.close()

    asyncio.run(read())
