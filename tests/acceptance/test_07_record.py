"""Real-stack walks of 07 §18.3, run by ./dev accept 07-record."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest
import yaml
from tests.acceptance import record_read_walks as record_walk
from tests.acceptance.test_01_architecture import (
    HEALTH,
    ROOT,
    bearer,
    owner_token,
    read_env,
    run_dev,
    show_status,
    stack_module,
)

from mission_control.adapters.postgres.postgres_session_recorder import PostgresSessionRecorder
from mission_control.adapters.postgres.scope import AsyncpgLoginPool
from mission_control.application.ports.blob_custody_port import BlobScope
from mission_control.domain.engine.compiler.compile_types import Address
from mission_control.domain.engine.scheduler.state import RunId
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
    "AC-11",
)


def _start_refused(process: str, env: Mapping[str, str], stack: Any) -> dict[str, Any]:
    """Read only this attempt's log and sample the health endpoint until restart exits."""
    log = find_generated_folder(ROOT) / "logs" / f"{process}.log"
    offset = log.stat().st_size if log.exists() else 0
    bind = env[stack.PROCESSES[process][1]]
    with ThreadPoolExecutor(max_workers=1) as executor:
        restart = executor.submit(run_dev, "restart", process)
        while not restart.done():
            assert not stack.is_health_answering(bind), f"{process} answered 200"
            time.sleep(0.1)
        done = restart.result()
    assert done.returncode == 1, (done.stdout, done.stderr)
    assert f"{process} exited with status 1" in done.stderr
    with log.open("rb") as stream:
        stream.seek(offset)
        envelopes = [
            json.loads(line) for line in stream if line.startswith(b"{") and b'"refusals"' in line
        ]
    (envelope,) = envelopes
    (refusal,) = envelope["refusals"]
    return refusal


def test_ac_6_start_without_object_storage() -> None:
    env, stack = read_env(), stack_module()
    stack.refuse_another_claim()
    stopped = False
    try:
        for process in stack.PROCESSES:
            stack.stop_process(process)
        stack.compose("stop", "object-storage")
        stopped = True
        for process in ("api", "work"):
            refusal = _start_refused(process, env, stack)
            assert (refusal["code"], refusal["reason"]) == ("STORE_UNAVAILABLE", "object_storage")
            assert refusal["why"] == (
                f"The custody bucket `{env['MC_OBJECT_STORAGE_BUCKET']}` "
                f"at `{env['MC_OBJECT_STORAGE_URL']}` did not answer."
            )
        from mission_control.bootstrap.process_settings import read_settings

        for process in ("scheduler", "ingress"):
            assert not any(
                name.startswith("MC_OBJECT_STORAGE") for name in read_settings(process, env).values
            )
            done = run_dev("restart", process)
            assert done.returncode == 0, done.stderr
            assert stack.is_health_answering(env[stack.PROCESSES[process][1]])
        stack.compose("start", "object-storage")
        stopped = False

        if os.name == "posix":
            key = Path(env["MC_OBJECT_STORAGE_ACCESS_KEY_FILE"])
            try:
                key.chmod(0o644)
                refusal = _start_refused("work", env, stack)
                assert (refusal["code"], refusal["reason"]) == ("REQUEST_INVALID", "wrong_type")
                assert "MC_OBJECT_STORAGE_ACCESS_KEY_FILE" in refusal["why"]
            finally:
                key.chmod(0o600)

        done = run_dev("up")
        assert done.returncode == 0, done.stderr
        assert all(stack.is_health_answering(env[name]) for name in HEALTH)
        stack.compose("stop", "object-storage")
        stopped = True
        response = show_status(env, **bearer(owner_token(env)))
        assert response.status_code == 200
        assert response.json()["reply"]["reachable"]["object_storage"] is False
    finally:
        if stopped:
            stack.compose("start", "object-storage")
        restored = run_dev("up")
        assert restored.returncode == 0, restored.stderr


@pytest.fixture(scope="module")
def record_run():
    from tests.acceptance.engine_walk import completed_f0

    with completed_f0() as (walk, seal):
        tenant = yaml.safe_load(Path(walk.env["MC_INSTALLATION_FILE"]).read_bytes())["tenant"]
        scope = BlobScope(TenantId(UUID(tenant["id"])), tenant["application"])
        yield walk.env, scope, RunId(UUID(seal["run_id"]))


@pytest.fixture(scope="module")
def ordinary_record():
    with record_walk.record_fixture(1) as (walk, _):
        return walk, record_walk.run_f0(walk)


@pytest.fixture(scope="module")
def large_records():
    with record_walk.record_fixture(2) as (walk, _):
        first = record_walk.run_f0(walk)
        output = record_walk.large_lines(walk, first)[1]
        _, modified = asyncio.run(record_walk.object_of(walk.env, output))
        return first, record_walk.run_f0(walk), modified


def test_ac_1_read_f0(ordinary_record):
    """Read both session logs. Compare submitted output bytes with their recorded digest."""
    record_walk.read_f0(*ordinary_record)


def test_ac_2_read_large_and_redacted_bodies(large_records, caplog):
    with record_walk.record_fixture(2) as (walk, _):
        record_walk.large_body(walk, *large_records, caplog)


def test_ac_3_resume_open_tool():
    from tests.acceptance.provider_resume_walks import crash_walk

    crash_walk("record-ac-3")


def test_ac_4_store_down_at_close():
    with record_walk.record_fixture(4) as (walk, folder):
        record_walk.interrupted_storage(walk, folder)


def test_ac_5_missing_then_restored(large_records):
    with record_walk.record_fixture(2) as (walk, _):
        record_walk.missing_object(walk, *large_records[:2])


def test_ac_7_every_page_size():
    with record_walk.record_fixture(7) as (walk, _):
        record_walk.long_log(walk, record_walk.run_f0(walk))


def test_ac_8_cross_tenant(ordinary_record):
    record_walk.cross_tenant(*ordinary_record)


def test_ac_9_append_entries_cases(ordinary_record):
    from tests.acceptance.record_batch_walks import append_entries_walk

    append_entries_walk(*ordinary_record)


def _message(key: str) -> dict:
    return {
        "op": "open",
        "key": "message:" + key,
        "kind": "message",
        "version": 1,
        "time": datetime.now(UTC).isoformat(),
        "actor": {"kind": "agent", "ref": None},
        "facts": {"message_id": key, "role": "agent"},
        "body": None,
        "uses": [],
        "trust": "inside",
        "filled_in": False,
    }


def test_ac_10_competing_writers(record_run):
    async def exercise():
        env, scope, run_id = record_run
        session = 1 + uuid4().int % 2_000_000_000
        api = AsyncpgLoginPool("mc_api", env["MC_DATABASE_URL_API"])

        async def writer(prefix):
            pool = AsyncpgLoginPool("mc_unit", env["MC_DATABASE_URL_UNIT"])
            recorder = PostgresSessionRecorder(pool)
            try:
                for batch in range(20):
                    ops = [_message(f"{prefix}-{batch}-{i}") for i in range(10)]
                    await recorder.append_entries(
                        scope, run_id, Address("scan"), 1, session, None, uuid4(), ops
                    )
            finally:
                await pool.close()

        try:
            await asyncio.gather(writer("left"), writer("right"))
            rows = await PostgresSessionRecorder(api).session_entries(
                scope, run_id, f"scan/attempt:1/session:{session}", 0, 401
            )
            assert [r.seq for r in rows] == list(range(1, 401))
            positions = [r.position for r in rows]
            assert positions == sorted(set(positions))
            assert len({r.key for r in rows}) == 400
        finally:
            await api.close()

    asyncio.run(exercise())


def test_ac_11_positions_taken_last(record_run):
    async def exercise():
        env, scope, run_id = record_run
        pool = AsyncpgLoginPool("mc_unit", env["MC_DATABASE_URL_UNIT"])
        recorder = PostgresSessionRecorder(pool)
        session = 1 + uuid4().int % 2_000_000_000
        address = f"scan/attempt:1/session:{session}"

        async def append(ops):
            return await recorder.append_entries(
                scope, run_id, Address("scan"), 1, session, None, uuid4(), ops
            )

        async def bind(conn):
            await conn.execute("SET LOCAL ROLE mc_owner")
            await conn.fetchval("SELECT set_config('mc.tenant_id', $1, true)", str(scope.tenant))

        try:
            initial = await append([_message("k")])
            async with pool.acquire() as writer:
                writer_pid = writer.get_server_pid()
            async with asyncpg.create_pool(
                env["MC_DATABASE_URL_ADMIN"], min_size=2, max_size=2
            ) as admin:
                async with admin.acquire() as holder, admin.acquire() as observer:
                    transaction = holder.transaction()
                    await transaction.start()
                    task = None
                    try:
                        await bind(holder)
                        await holder.fetchrow(
                            "SELECT id FROM mission_control.run WHERE id=$1 FOR NO KEY UPDATE",
                            run_id,
                        )
                        task = asyncio.create_task(
                            append(
                                [
                                    {
                                        "op": "close",
                                        "kind": "message",
                                        "key": "message:k",
                                        "reopened": initial.entries[0].reopened,
                                        "facts": {"chars": 0},
                                        "body": {
                                            "hash": "sha256:" + hashlib.sha256(b"").hexdigest(),
                                            "size": 0,
                                            "media_type": "text/plain",
                                            "inline": "",
                                            "excerpt": "",
                                            "not_kept": False,
                                        },
                                    },
                                    _message("k2"),
                                ]
                            )
                        )
                        async with asyncio.timeout(15):
                            while not await observer.fetchval(
                                "SELECT EXISTS(SELECT FROM pg_stat_activity a "
                                "WHERE a.pid=$1 AND $2=ANY(pg_blocking_pids(a.pid)))",
                                writer_pid,
                                holder.get_server_pid(),
                            ):
                                if task.done():
                                    raise AssertionError(
                                        "append returned before the position lock"
                                    ) from task.exception()
                                await asyncio.sleep(0.025)
                        with pytest.raises(asyncpg.LockNotAvailableError):
                            async with observer.transaction():
                                await bind(observer)
                                await observer.fetchrow(
                                    "SELECT id FROM mission_control.entry "
                                    "WHERE run_id=$1 AND address=$2 "
                                    "AND key='message:k' FOR UPDATE NOWAIT",
                                    run_id,
                                    address,
                                )
                    finally:
                        await transaction.rollback()
                        if task is not None:
                            reply = await asyncio.wait_for(task, 10)
            assert [op.outcome for op in reply.ops] == ["closed", "inserted"]
            assert reply.entries[1].position > initial.entries[0].position
        finally:
            await pool.close()

    asyncio.run(exercise())
