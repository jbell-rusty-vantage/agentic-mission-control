"""07 AC-9 exercises the record contract through the installed PostgreSQL logins."""

import asyncio
import base64
import json
from contextlib import AsyncExitStack
from pathlib import Path
from uuid import UUID, uuid4, uuid5

import asyncpg
import pytest
import yaml
from tests.acceptance.late_worker_batch import verify_late_batches
from tests.acceptance.record_read_walks import storage
from tests.conformance.deep_agents.record_fixture import real_provider

from mission_control.adapters.postgres.postgres_session_recorder import PostgresSessionRecorder
from mission_control.adapters.postgres.scope import AsyncpgLoginPool, Scope
from mission_control.adapters.postgres.wrappers import functions
from mission_control.adapters.providers.deep_agents.checkpoint_store import thread_id
from mission_control.application.ports.blob_custody_port import BlobScope
from mission_control.application.ports.session_recorder_port import ClaimedBatch
from mission_control.application.record.session_recorder import SessionRecorder
from mission_control.bootstrap.api_process import ApiProcess
from mission_control.bootstrap.process_settings import read_settings
from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control.domain.engine.compiler.compile_types import Address
from mission_control.domain.engine.scheduler.state import RunId
from mission_control.domain.engine.unit_wire import UnitRef
from mission_control.domain.record.entry_types import RecordError

BINARY = bytes(range(64))
UNICODE = "a" * 1999 + "\U0001f600" + "end"
MESSAGE_IDS = tuple("sk-" + char * 40 for char in "xy")


def body(name):
    content = {
        "binary": BINARY,
        "unicode": UNICODE.encode(),
        "other": b"b",
        "too_large": bytes(65537),
        "blob": b"07 AC-9 stored blob",
        "missing": b"07 AC-9 absent bytes",
        "not_kept": b"07 AC-9 absent bytes",
    }.get(name, b"a")
    result = {
        "size": len(content),
        "hash": hash_bytes(content),
        "media_type": "image/png" if name == "binary" else "text/plain",
        "excerpt": None if name == "binary" else "a",
        "not_kept": name in ("not_kept", "inline_not_kept"),
        "inline": None
        if name in ("missing", "not_kept", "blob")
        else base64.b64encode(content).decode(),
    }
    if name == "upper_hash":
        result["hash"] = result["hash"].upper()
    elif name == "wrong_size":
        result["size"] += 1
    elif name == "long_excerpt":
        result["excerpt"] = "a" * 2001
    return result


def operation(fields):
    fields = {"op": fields} if isinstance(fields, str) else dict(fields)
    kind = fields["op"]
    base = {"op": kind, "kind": "message", "key": "message:a"}
    if kind == "open":
        base.update(
            version=1,
            time="2026-02-01T00:00:00Z",
            actor={"kind": "agent", "ref": None},
            facts={"message_id": "a", "role": "agent"},
            body=None,
            uses=[],
            trust="inside",
            filled_in=False,
        )
    elif kind == "close":
        base.update(reopened=0, facts={"chars": 1}, body=None)
    elif kind == "abandon":
        base.update(reopened=0, reason="interrupted")
    elif kind == "abandon_open":
        base = {"op": kind, "reason": "worker_lost"}
    if "body_fixture" in fields:
        fields["body"] = body(fields.pop("body_fixture"))
    for key in ("key", "level_note"):
        if key + "_length" in fields:
            fields[key] = "a" * fields.pop(key + "_length")
    if "omit" in fields:
        del base[fields.pop("omit")]
    return {**base, **fields}


def compare_rows(rows, expected):
    assert len(rows) == len(expected)
    assert [r.seq for r in rows] == list(range(1, len(rows) + 1))
    assert [r.position for r in rows] == sorted({r.position for r in rows})
    for row, want in zip(rows, expected, strict=True):
        for k, v in want.items():
            if k == "body_state":
                actual = row.body.state
            elif k == "time":
                actual = row.time.isoformat()
            else:
                actual = getattr(row, k)
            assert actual == v, (k, actual, v)


async def run_case(case, recorder, reader, scope, run_id):
    seen = {}
    positions = {}
    claimed_batches = {}
    driver_openings = {}
    session = case["session"]
    address = f"scan/attempt:1/session:{session}"
    for number, batch in enumerate(case["batches"]):
        identity = uuid5(run_id, f"{session}-{batch.get('id', number)}")
        ops = [operation(spec) for spec in batch["ops"]] * batch.get("times", 1)
        submission = identity
        if "driver" in batch:
            thread = thread_id(run_id, "scan", 1, session)
            driver = tuple(batch["driver"])
            observed = driver_openings.setdefault(driver, {})
            submission = claimed_batches.setdefault(
                identity, ClaimedBatch(identity, (thread, driver), dict(observed))
            )
            if batch.get("claim"):
                await functions.claim_provider_session(
                    recorder.pool, Scope(scope.tenant, scope.application), thread, *driver
                )
        send = recorder.append_entries(
            scope,
            run_id,
            Address("scan"),
            batch.get("attempt", 1),
            session,
            None,
            submission,
            ops,
        )
        if "error" in batch:
            with pytest.raises(RecordError) as refused:
                await send
            state, code, *reason = batch["error"]
            assert refused.value.__cause__.sqlstate == state and refused.value.code == code
            if reason:
                assert refused.value.detail["reason"] == reason[0]
            assert set(batch.get("detail_keys", ())) <= refused.value.detail.keys()
        else:
            result = await send
            if isinstance(submission, ClaimedBatch) and not submission.attempts:
                observed.update({entry.key: entry.reopened for entry in result.entries})
            assert [op.outcome for op in result.ops] == batch["outcomes"]
            if "differs" in batch:
                assert [op.differs for op in result.ops] == batch["differs"]
            if "abandoned" in batch:
                assert result.abandoned == batch["abandoned"] and result.ops[-1].key is None
            if batch.get("repeat"):
                assert result == seen[identity]
            seen[identity] = result
            for row in result.entries:
                assert (row.seq, row.position) == positions.setdefault(
                    row.key, (row.seq, row.position)
                )
        if "rows" in batch:
            compare_rows(
                await reader.session_entries(scope, run_id, address, None, 100), batch["rows"]
            )
    rows = await reader.session_entries(scope, run_id, address, None, 100)
    compare_rows(rows, case["rows"])
    if case["name"] == "batch_replay":
        assert rows[-1].position == rows[-2].position + 1


async def database_cases(env, run_id, cases):
    async with AsyncExitStack() as stack:
        process = ApiProcess(read_settings("api", env))
        stack.push_async_callback(process.services.pool.close)
        stack.push_async_callback(process.services.close_storage)
        for name in ("run_entries", "run_entry"):
            handlers = process.operations.by_name[name].handler.__self__
            recorder = handlers.entries
            assert isinstance(recorder, SessionRecorder)
            assert recorder.port.pool is process.services.pool
            assert process.services.pool.login == "mc_api"
        custody, db_scope, api = await stack.enter_async_context(storage(env))
        scope = BlobScope(db_scope.tenant, db_scope.application)
        unit = AsyncpgLoginPool("mc_unit", env["MC_DATABASE_URL_UNIT"])
        stack.push_async_callback(unit.close)
        recorder, reader = PostgresSessionRecorder(unit), PostgresSessionRecorder(api)
        digest = await custody.put(scope.tenant, b"07 AC-9 stored blob", "text/plain")
        for case in cases:
            try:
                await run_case(case, recorder, reader, scope, run_id)
            except Exception as error:
                error.add_note(f"07 AC-9 case {case['name']}")
                raise
        ref = UnitRef(db_scope.tenant, db_scope.application, run_id, "scan", 1)
        async with real_provider(env, ref) as fixture:
            await verify_late_batches(fixture, 114)
        for coro, code, state, detail in (
            (
                functions.record_blob(unit, db_scope, "bad", 1, "text/plain", None, False),
                "BLOB_INVALID",
                "MC708",
                {"hash", "size", "media_type", "outside"},
            ),
            (
                functions.record_blob(unit, db_scope, digest, 999, "text/plain", None, False),
                "BLOB_SIZE_CONFLICT",
                "MC709",
                {"hash", "stored_size", "size"},
            ),
            (functions.mark_blob_lost(unit, db_scope, "bad"), "BLOB_INVALID", "MC708", {"hash"}),
            (functions.tenant_application(unit, uuid4()), "TENANT_UNKNOWN", "MC712", {"tenant_id"}),
        ):
            with pytest.raises(asyncpg.PostgresError) as caught:
                await coro
            assert (caught.value.message, caught.value.sqlstate) == (code, state)
            assert set(json.loads(caught.value.detail)) == detail
        with pytest.raises(asyncpg.InsufficientPrivilegeError) as wrong:
            await reader.append_entries(
                scope, run_id, Address("scan"), 1, 112, None, uuid4(), [operation("open")]
            )
        assert wrong.value.sqlstate == "42501"
        messages = []
        for message_id in MESSAGE_IDS:
            # Simulate a record written before this free-text redaction rule existed.
            raw = message_id.encode()
            messages.append(
                operation(
                    {
                        "op": "open",
                        "key": f"message:{message_id}",
                        "facts": {"message_id": message_id, "role": "agent"},
                        "cause": {"kind": "entry", "id": messages[0]["key"]} if messages else None,
                        "body": {
                            **body("inline"),
                            "size": len(raw),
                            "hash": hash_bytes(raw),
                            "inline": base64.b64encode(raw).decode(),
                            "excerpt": message_id,
                        },
                    }
                )
            )
        await recorder.append_entries(
            scope, run_id, Address("scan"), 1, 227, None, uuid4(), messages
        )
        for session in range(200, 226):
            await recorder.append_entries(
                scope, run_id, Address("scan"), 1, session, None, uuid4(), [operation("open")]
            )
        return await reader.run_sessions(scope, run_id)


def append_entries_walk(walk, run):
    cases = yaml.safe_load(
        (Path(__file__).parent / "data/07_record_append_entries.yaml").read_bytes()
    )["cases"]
    sessions = asyncio.run(database_cases(walk.env, RunId(UUID(run)), cases))
    fields = {"run_id": run, "address": "scan/attempt:1/session:227"}
    messages = walk.reply(walk.request("run_entries", fields))["entries"]
    assert [row["facts"]["message_id"] for row in messages] == list(MESSAGE_IDS)
    assert [row["key"] for row in messages] == ["message:" + value for value in MESSAGE_IDS]
    assert messages[1]["cause"] == {"kind": "entry", "id": messages[0]["key"]}
    for row in messages:
        assert row["excerpt"] == "[redacted:api_key_sk]"
        opened = walk.reply(walk.request("run_entry", {**fields, "address": row["address"]}))
        assert opened["redacted"] and opened["text"] == row["excerpt"]
    for prefix in ("", "scan", "scan/attempt:1", "summarize", "scan/attempt:1/session:20"):
        expected = sorted(
            s for s in sessions if not prefix or s == prefix or s.startswith(prefix + "/")
        )
        if prefix in ("", "scan", "scan/attempt:1"):
            assert len(expected) > 25
        params = {"run_id": run, "address": prefix, "limit": 10}
        first = walk.reply(walk.request("run_entries", params))
        assert first["sessions"] == expected[:25] and first["sessions_more"] == max(
            0, len(expected) - 25
        )
        if first["next"] is not None:
            following = walk.reply(walk.request("run_entries", {**params, "after": first["next"]}))
            assert (following["sessions"], following["sessions_more"]) == ([], 0)
    binary = next(case for case in cases if case["name"] == "binary_inline")
    opened = walk.reply(
        walk.request(
            "run_entry",
            {"run_id": run, "address": f"scan/attempt:1/session:{binary['session']}/entry:1"},
        )
    )
    assert opened["text"] is None and base64.b64decode(opened["base64"], validate=True) == BINARY
    params = {
        "run_id": run,
        "address": f"scan/attempt:1/session:{binary['session']}/entry:2",
        "limit": 2000,
    }
    first = walk.reply(walk.request("run_entry", params))
    following = walk.reply(walk.request("run_entry", {**params, "offset": first["next"]}))
    assert first["next"] == 1999 and first["text"] + following["text"] == UNICODE
    inside = walk.reply(walk.request("run_entry", {**params, "offset": 2000}))
    assert (inside["offset"], inside["text"], inside["next"]) == (2003, "end", None)
    # A negative offset is outside the declared limit (the edge); one past the end, the body's.
    past_end = len(UNICODE.encode()) + 1
    for offset, code in ((-1, "REQUEST_INVALID"), (past_end, "SLICE_OUT_OF_RANGE")):
        (refusal,) = walk.request("run_entry", {**params, "offset": offset}).json()["refusals"]
        assert refusal["code"] == code
