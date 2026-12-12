"""Section 8 on the installed mc_api login, plus its internal functions as mc_owner."""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import asyncpg
import pytest
import yaml
from tests.acceptance.launch_sql_parity import _owner
from tests.acceptance.record_read_walks import storage

from mission_control.adapters.postgres.scope import AsyncpgLoginPool, Scope
from mission_control.adapters.postgres.wrappers import functions, reads
from mission_control.domain.catalog.catalog_items import version_key
from mission_control.domain.engine.canonical_json import hash_bytes, hash_canonical, write_canonical
from mission_control.domain.surface.edge_types import TenantId

ROOT = Path(__file__).resolve().parents[2]
CASES = Path(__file__).parent / "data" / "08_agent_configuration_functions.yaml"


async def _refused(call, state, message, **fields):
    with pytest.raises(asyncpg.PostgresError) as error:
        await call
    assert (error.value.sqlstate, error.value.message) == (state, message)
    detail = json.loads(error.value.detail)
    assert all(detail[k] == value for k, value in fields.items()), detail


class Walk:
    def __init__(self, env):
        self.env = env
        installation = yaml.safe_load(Path(env["MC_INSTALLATION_FILE"]).read_bytes())
        tenant = installation["tenant"]
        self.scope = Scope(TenantId(UUID(tenant["id"])), tenant["application"])
        self.person = UUID(installation["owner"]["principal"])
        self.pool = AsyncpgLoginPool("mc_api", env["MC_DATABASE_URL_API"])
        self.admin = AsyncpgLoginPool("mc_owner", env["MC_DATABASE_URL_ADMIN"])
        self.prefix = uuid4().hex[:12]

    def ref(self, template):
        return template.replace("ac8-", f"ac8-{self.prefix}-")

    def audit(self, operation):
        return {
            "p_operation": operation,
            "p_audit_id": uuid4(),
            "p_subject_id": self.person,
            "p_actor_chain": [{"kind": "person", "principal": str(self.person)}],
            "p_authority": {"grant": "owner"},
            "p_request_id": str(uuid4()),
        }

    def put(self, ref, body=None, act=False, pool=None, **changes):
        document = write_canonical({"ref": ref, "body": body or {}}).decode()
        server = ref.startswith("mcp_server:")
        args = {
            "p_tenant_id": self.scope.tenant,
            "p_ref": ref,
            "p_hash": hash_bytes(document.encode()),
            "p_document": document,
            "p_admitted": True,
            "p_runnable": True,
            "p_tool_definitions": [] if server else None,
            "p_definitions_hash": hash_canonical([]) if server else None,
            "p_replace": False,
        }
        args.update(self.audit("catalog_put") if act else dict.fromkeys(self.audit("catalog_put")))
        if changes.get("p_document") is not None and "p_hash" not in changes:
            args["p_hash"] = hash_bytes(changes["p_document"].encode())
        return functions.put_catalog_item(pool or self.pool, self.scope, **(args | changes))

    def state(self, ref, state, **changes):
        args = (
            {"p_tenant_id": self.scope.tenant, "p_ref": ref, "p_state": state}
            | self.audit({"retired": "catalog_retire"}.get(state, "catalog_revoke"))
            | changes
        )
        return functions.set_catalog_item_state(self.pool, self.scope, **args)

    def approve(self, ref, definitions, **changes):
        args = (
            {
                "p_tenant_id": self.scope.tenant,
                "p_ref": ref,
                "p_tool_definitions": definitions,
                "p_definitions_hash": hash_canonical(definitions),
            }
            | self.audit("catalog_approve_tools")
            | changes
        )
        return functions.approve_item_definitions(self.pool, self.scope, **args)

    def read(self, refs, **changes):
        args = {
            "p_tenant_id": self.scope.tenant,
            "p_owner_id": self.person,
            "p_refs": refs,
        } | changes
        return functions.read_catalog_items(self.pool, self.scope, **args)

    async def audits(self, ref):
        async with _owner(self.admin, self.scope) as connection:
            rows = await connection.fetch(
                "SELECT outcome, subject_id FROM mission_control.audit_row "
                "WHERE inputs->>'ref'=$1 ORDER BY at",
                ref,
            )
            assert all(row["subject_id"] == self.person for row in rows)
            return [row["outcome"] for row in rows]

    async def internal(self, statement, *args):
        async with _owner(self.admin, self.scope) as connection:
            return await connection.fetchval(statement, *args)

    def moved(self, entries, **changes):
        return self.internal(
            "SELECT mission_control.lock_moved($1,$2,$3)",
            changes.get("tenant", self.scope.tenant),
            self.person,
            entries,
        )


@asynccontextmanager
async def _walk(env) -> AsyncIterator[Walk]:
    walk = Walk(env)
    try:
        yield walk
    finally:
        await walk.pool.close()
        await walk.admin.close()


async def _put(w, case):
    ref = w.ref(case["ref"])
    before = int((await w.read([]))["generation"])
    first = await w.put(ref, act=True)
    assert first["created"] and int(first["generation"]) == before + 1
    assert await w.put(ref, act=True) == first | {"created": False}
    assert await w.audits(ref) == ["item_put"]
    assert (await w.read([ref]))["items"][ref]["publisher_id"] == str(w.person)
    await _refused(
        w.put(ref, {"different": True}), "MC802", "ITEM_VERSION_EXISTS", ref=ref, hash=first["hash"]
    )
    for invalid in case["invalid"]:
        value = invalid["value"]
        if invalid["field"] == "document" and isinstance(value, str):
            value = value.replace("$REF", ref)
        changes = {"p_" + invalid["field"]: value}
        await _refused(
            w.put(ref, **changes),
            "MC801",
            "ITEM_INVALID",
            reason=invalid["reason"],
            ref=changes.get("p_ref", ref),
        )
    await _refused(w.put(ref, p_audit_id=uuid4()), "MC899", "act", reason="act")
    await _refused(w.put(ref, act=True, p_replace=True), "MC899", "act", reason="act")
    seed = ref.replace("@1", "@2")
    before_failure = await w.read([ref, seed])
    assert before_failure["generation"] == first["generation"]
    await _refused(w.put(seed, act=True, p_subject_id=uuid4()), "MC499", "actor_unknown")
    assert await w.read([ref, seed]) == before_failure
    assert await w.audits(seed) == []
    await w.put(seed, p_admitted=False)
    assert await w.audits(seed) == []
    moving = seed.replace("@2", "@latest")
    snapshot = await w.read([seed, moving])
    assert (
        snapshot["items"][seed]["publisher_id"] is None and not snapshot["items"][seed]["admitted"]
    )
    assert snapshot["resolved"][moving] == ref
    replaced = await w.put(seed, {"replacement": True}, p_replace=True)
    assert replaced["created"] and int(replaced["generation"]) == int(snapshot["generation"]) + 1
    expected = write_canonical({"ref": seed, "body": {"replacement": True}})
    stored = (await w.read([seed]))["items"][seed]
    assert stored["document"].encode() == expected
    assert stored["hash"] == replaced["hash"] == hash_bytes(expected)
    assert stored["admitted"] and stored["runnable"] and stored["state"] == "active"
    await w.state(seed, "retired")
    restored = await w.put(seed, {"replacement": True}, p_replace=True)
    assert restored["created"] and (await w.read([seed]))["items"][seed]["state"] == "active"


async def _state(w, case):
    ref = w.ref(case["ref"])
    await _refused(w.state(ref, "retired"), "MC803", "ITEM_NOT_FOUND", ref=ref)
    await _refused(w.state(ref, "active"), "MC801", "ITEM_INVALID", ref=ref, reason="state")
    await _refused(w.state(ref, "retired", p_subject_id=None), "MC899", "act", reason="act")
    previous = await w.put(ref)
    for state, changed in zip(case["transitions"], case["changed"], strict=True):
        result = await w.state(ref, state)
        assert result["changed"] is changed and result["state"] == state
        assert int(result["generation"]) == int(previous["generation"]) + int(changed)
        previous = result
    assert await w.audits(ref) == ["item_retired", "item_revoked"]
    await _refused(
        w.state(ref, "retired"),
        "MC804",
        "ITEM_STATE_REFUSED",
        ref=ref,
        **{"from": "revoked", "to": "retired"},
    )
    direct = ref.replace("@1", "@2")
    await w.put(direct)
    assert (await w.state(direct, "revoked"))["changed"]
    assert await w.audits(direct) == ["item_revoked"]


async def _approve(w, case):
    ref, definitions = w.ref(case["ref"]), case["definitions"]
    await _refused(w.approve(ref, definitions), "MC803", "ITEM_NOT_FOUND", ref=ref)
    await w.put(ref)
    for bad in case["invalid_definitions"]:
        await _refused(w.approve(ref, bad), "MC801", "ITEM_INVALID", ref=ref, reason="definitions")
        await _refused(
            w.put(ref, p_tool_definitions=bad),
            "MC801",
            "ITEM_INVALID",
            ref=ref,
            reason="definitions",
        )
    await _refused(w.approve(ref, definitions, p_audit_id=None), "MC899", "act", reason="act")
    before = (await w.read([ref]))["items"][ref]
    changed = await w.approve(ref, definitions)
    assert changed["changed"] and changed["definitions_hash"] == hash_canonical(definitions)
    assert await w.approve(ref, definitions) == changed | {"changed": False}
    after = (await w.read([ref]))["items"][ref]
    assert after == before | {
        "tool_definitions": definitions,
        "definitions_hash": changed["definitions_hash"],
    }
    assert await w.audits(ref) == ["definitions_approved"]
    await w.state(ref, "revoked")
    await _refused(
        w.approve(ref, definitions),
        "MC804",
        "ITEM_STATE_REFUSED",
        ref=ref,
        **{"from": "revoked", "to": "revoked"},
    )
    skill = ref.replace("mcp_server:", "skill:")
    await w.put(skill)
    await _refused(
        w.approve(skill, definitions), "MC805", "ITEM_KIND_MISMATCH", ref=skill, kind="skill"
    )


async def _read(w, case):
    base = w.ref(case["ref"]).split("@")[0]
    low, middle, high = [f"{base}@{v}" for v in case["versions"]]
    for ref in (low, middle, high):
        await w.put(ref)
    moving, missing = base + "@latest", base + "@99"
    await w.state(high, "retired")
    snap = await w.read([low, high, moving, missing, "bad", moving])
    assert snap["resolved"] == {low: low, high: high, moving: middle, missing: None, "bad": None}
    assert set(snap["items"]) == {low, high, middle}
    assert snap["items"][high]["state"] == "retired"
    for ref in (low, middle):
        await w.state(ref, "retired")
    assert (await w.read([moving]))["resolved"][moving] == high
    empty = await w.read([])
    assert empty["items"] == empty["resolved"] == {} and empty["generation"].isdigit()
    for refs, reason in [(None, "refs"), ([None], "refs"), ([moving] * 2001, "too_many")]:
        await _refused(w.read(refs), "MC801", "ITEM_INVALID", ref=None, reason=reason)
    await _refused(w.read([], p_owner_id=None), "MC801", "ITEM_INVALID", ref=None, reason="owner")


def _entry(written, exact, digest):
    return {
        "written": written,
        "exact": exact,
        "hash": digest,
        "footprint": None,
        "tool_definitions": None,
    }


async def _lock_moved(w, case):
    ref = w.ref(case["ref"])
    exact = ref.replace("-lock@", "-exact@")
    moving = ref.replace("@1", "@latest")
    first = await w.put(ref)
    second = await w.put(exact)
    entries = {
        moving: _entry(moving, ref, first["hash"]),
        exact: _entry(exact, exact, second["hash"]),
    }
    assert await w.moved(entries) == []
    await w.put(ref.replace("@1", "@2"))
    await w.state(exact, "retired")
    assert await w.moved(entries) == sorted(entries)
    for bad in (None, [], False):
        await _refused(w.moved(bad), "MC899", "entries", reason="entries")


async def _seal(w, case):
    ref = w.ref(case["ref"])
    row = await w.put(ref)
    entries = {ref: _entry(ref, ref, row["hash"])}
    lock = hash_canonical(entries)
    workflow, run = uuid4(), uuid4()
    async with storage(w.env) as (custody, _, _):
        blob = await custody.put(w.scope.tenant, b"{}", "application/json")
    check = await functions.record_check(
        w.pool,
        w.scope,
        w.scope.tenant,
        workflow,
        blob,
        hash_canonical(ref),
        "dev",
        row["generation"],
        "1",
        "passed",
        [],
        [],
        [],
        None,
        lock,
        entries,
        w.person,
        [{"kind": "person", "principal": str(w.person)}],
        {"grant": "owner"},
    )
    await w.state(ref, "retired")
    audit = w.audit("launch_submit")
    operation = functions.seal_configuration(
        w.pool,
        w.scope,
        run,
        uuid4(),
        "CAT008",
        workflow,
        w.person,
        "1.0",
        blob,
        blob,
        blob,
        blob,
        blob,
        1,
        blob,
        lock,
        check,
        blob,
        blob,
        None,
        "scheduler",
        1,
        1,
        1,
        1,
        "by_address",
        [blob],
        None,
        run,
        "{}",
        {},
        [],
        datetime.now(UTC) + timedelta(days=1),
        **audit,
        p_audit_inputs={},
    )
    await _refused(operation, "MC400", "CATALOG_MOVED", reason=None, moved=[ref])
    assert not await reads.launch_view(w.pool, w.scope, run)
    assert not await w.internal(
        "SELECT EXISTS(SELECT FROM mission_control.audit_row WHERE id=$1)", audit["p_audit_id"]
    )


async def _version_key(w, case):
    cases = yaml.safe_load((ROOT / case["cases"]).read_bytes())
    query = "SELECT mission_control.catalog_version_key($1)"
    for versions in cases["ordered"]:
        keys = [await w.internal(query, v) for v in versions]
        assert keys == [version_key(v) for v in versions] == sorted(keys)
    for invalid in [*cases["refused"], None]:
        await _refused(w.internal(query, invalid), "MC899", "version_key", reason="version_key")


async def _tenant(w, case):
    ref = w.ref(case["ref"])
    for other in (uuid4(), None):
        await _refused(w.put(ref, p_tenant_id=other), "MC899", "tenant", reason="tenant")
        await _refused(
            w.state(ref, "retired", p_tenant_id=other), "MC899", "tenant", reason="tenant"
        )
        await _refused(w.approve(ref, [], p_tenant_id=other), "MC899", "tenant", reason="tenant")
        await _refused(w.read([], p_tenant_id=other), "MC899", "tenant", reason="tenant")
        await _refused(w.moved({}, tenant=other), "MC899", "tenant", reason="tenant")


async def _cases(env):
    cases = yaml.safe_load(CASES.read_bytes())
    async with _walk(env) as walk:
        for group in (_put, _state, _approve, _read, _lock_moved, _seal, _version_key, _tenant):
            await group(walk, cases[group.__name__.removeprefix("_")])


def run_contract_walk(env):
    asyncio.run(_cases(env))


async def _concurrent_puts(env):
    async with _walk(env) as w, _walk(env) as other:
        for different in (False, True):
            for i in range(20):
                ref = w.ref(f"skill:ac8-concurrent-{int(different)}-{i}@1")
                results = await asyncio.gather(
                    w.put(ref, {"body": 0}),
                    w.put(ref, {"body": int(different)}, pool=other.pool),
                    return_exceptions=True,
                )
                writes = [r for r in results if isinstance(r, dict) and r["created"]]
                assert len(writes) == 1, results
                if different:
                    failures = [r for r in results if isinstance(r, asyncpg.PostgresError)]
                    assert len(failures) == 1 and failures[0].sqlstate == "MC802", results
                    assert json.loads(failures[0].detail) == {"ref": ref, "hash": writes[0]["hash"]}
                else:
                    assert all(
                        isinstance(r, dict) and r["hash"] == writes[0]["hash"] for r in results
                    ), results
                assert (
                    await w.internal(
                        "SELECT count(*) FROM mission_control.catalog_item WHERE ref=$1", ref
                    )
                    == 1
                )


def run_concurrent_puts(env):
    asyncio.run(_concurrent_puts(env))
