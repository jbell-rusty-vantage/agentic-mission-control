"""10, 18.5: section 8's functions and reads, group by group, on the logins each names.

Run by `test_10_sandbox_and_environment.py` (file 1) from
`data/10_sandbox_and_environment_functions.yaml` (file 3), through 01's wrappers with the tenant's
scope; the exit's two functions on `mc_exit` once the installer gives that login a password
(MCB-30), and not walked before. The 500 rows of `too_many` are made as `mc_owner` inside a
transaction that is rolled back after the refusal.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import asyncpg
import pytest
import yaml
from tests.acceptance.launch_sql_parity import _owner

from mission_control.adapters.postgres.scope import AsyncpgLoginPool, Scope
from mission_control.adapters.postgres.wrappers import functions, reads
from mission_control.domain.sandbox.sandbox_rules import sandbox_id
from mission_control.domain.surface.edge_types import TenantId

CASES = Path(__file__).parent / "data" / "10_sandbox_and_environment_functions.yaml"
SEALED = bytes(range(40))  # stands for a sealed value: the database never opens it


async def refused(call, state, message, **detail):
    with pytest.raises(asyncpg.PostgresError) as error:
        await call
    assert (error.value.sqlstate, error.value.message) == (state, message), error.value
    found = json.loads(error.value.detail or "{}")
    assert all(found.get(k) == v for k, v in detail.items()), found


class Walk:
    def __init__(self, env: dict[str, str]) -> None:
        installation = yaml.safe_load(Path(env["MC_INSTALLATION_FILE"]).read_bytes())
        tenant = installation["tenant"]
        self.scope = Scope(TenantId(UUID(tenant["id"])), tenant["application"])
        self.tenant = self.scope.tenant
        self.person = UUID(installation["owner"]["principal"])
        self.api = AsyncpgLoginPool("mc_api", env["MC_DATABASE_URL_API"])
        self.unit = AsyncpgLoginPool("mc_unit", env["MC_DATABASE_URL_UNIT"])
        self.admin = AsyncpgLoginPool("mc_owner", env["MC_DATABASE_URL_ADMIN"])
        self.exit_url = env.get("MC_DATABASE_URL_EXIT")
        self.prefix = "w" + uuid4().hex[:8]
        self.cases = yaml.safe_load(CASES.read_text(encoding="utf-8"))

    def name(self, word: str) -> str:
        return f"{self.prefix}_{word}"

    def act(self) -> dict[str, object]:
        return {
            "p_audit_id": uuid4(),
            "p_subject_id": self.person,
            "p_actor_chain": [{"kind": "person", "principal": str(self.person)}],
            "p_authority": {"grant": "owner"},
            "p_request_id": str(uuid4()),
        }

    def put(self, name: str, hosts=("keyed.fixture.test",), **changes):
        args = {"p_tenant_id": self.tenant, "p_name": name, "p_sealed": SEALED, "p_key_id": "k1",
                "p_hosts": list(hosts)} | self.act() | changes  # fmt: skip
        return functions.put_secret(self.api, self.scope, **args)

    def archive(self, name: str, **changes):
        args = {"p_tenant_id": self.tenant, "p_name": name} | self.act() | changes
        return functions.archive_secret(self.api, self.scope, **args)

    def ceiling(self, hosts, **changes):
        args = {"p_tenant_id": self.tenant, "p_hosts": list(hosts)} | self.act() | changes
        return functions.set_host_ceiling(self.api, self.scope, **args)

    async def audits(self, operation: str, key: str, value: object) -> int:
        async with _owner(self.admin, self.scope) as connection:
            rows = await connection.fetch(
                "SELECT inputs FROM mission_control.audit_row WHERE operation = $1", operation
            )
        return sum(json.loads(r["inputs"]).get(key) == value for r in rows)

    async def attempt(self) -> asyncpg.Record:
        async with _owner(self.admin, self.scope) as connection:
            row = await connection.fetchrow(
                "SELECT run_id, address, attempt, settled_at FROM mission_control.unit_attempt "
                "WHERE settled_at IS NOT NULL ORDER BY settled_at LIMIT 1"
            )
        assert row is not None, "the walk needs one settled unit attempt (07's F0 walk makes one)"
        return row

    def claim(self, attempt, recipe, *, sid=None, network="locked", hosts=(), **changes):
        args = {
            "p_tenant_id": self.tenant,
            "p_id": sid or sandbox_id(self.tenant, str(attempt["run_id"]), attempt["address"],
                                      attempt["attempt"]),
            "p_provider": "docker", "p_run_id": attempt["run_id"],
            "p_unit_address": attempt["address"], "p_attempt": attempt["attempt"],
            "p_recipe_hash": recipe, "p_size": "small", "p_network": network,
            "p_hosts": list(hosts), "p_grants": [],
        } | changes  # fmt: skip
        return functions.claim_sandbox(self.unit, self.scope, **args)

    def move(self, sid, state, address=None, **changes):
        args = {"p_tenant_id": self.tenant, "p_id": sid, "p_state": state,
                "p_exit_address": address} | changes  # fmt: skip
        return functions.set_sandbox_state(self.unit, self.scope, **args)

    async def close(self) -> None:
        for pool in (self.api, self.unit, self.admin):
            await pool.close()


class _RolledBack(Exception):
    """Ends the fixture's transaction: the 500 rows it made are rolled back with it."""


async def _fill_and_put(w: Walk, many: dict) -> None:
    async with _owner(w.admin, w.scope) as connection:
        held = await connection.fetchval("SELECT count(*) FROM mission_control.secret")
        await connection.execute(
            "INSERT INTO mission_control.secret (tenant_id, name, state, sealed, key_id, hosts, "
            "created_at, changed_at, changed_by) SELECT $1, $2 || '_' || n, 'active', $3, 'k1', "
            "ARRAY['a.example.com'], now(), now(), $4 FROM generate_series(1, $5) AS n",
            w.tenant, w.name("fill"), SEALED, w.person, many["limit"] - held,
        )  # fmt: skip
        with pytest.raises(asyncpg.PostgresError) as error:
            await connection.fetchval(
                "SELECT mission_control.put_secret($1,$2,$3,'k1',ARRAY['a.example.com'],$4,$5,"
                "$6::jsonb,'{\"grant\":\"owner\"}'::jsonb,$7)",
                w.tenant, w.name("one_more"), SEALED, uuid4(), w.person,
                json.dumps([{"kind": "person", "principal": str(w.person)}]), str(uuid4()),
            )  # fmt: skip
        assert (error.value.sqlstate, error.value.message) == (many["state"], many["message"])
        assert json.loads(error.value.detail)["reason"] == many["reason"]
        raise _RolledBack


async def secret_group(w: Walk) -> None:
    case = w.cases["secret"]
    name = w.name("key")
    first = await w.put(name, case["put_new"]["hosts"])
    assert first == {"name": name, "created": True, "hosts": case["put_new"]["hosts"]}
    await w.archive(name)
    again = await w.put(name)
    assert again["created"] is False
    rows = await functions.read_secrets(w.api, w.scope, w.tenant, [name, w.name("absent")])
    assert set(rows) == {name} and rows[name]["state"] == "active"
    assert rows[name]["sealed"] is not None and rows[name]["key_id"] == "k1"
    for bad in case["invalid"]:
        value = SEALED[:5] if bad["value"] == "short" else bad["value"]
        detail = {"reason": bad["reason"]} if "reason" in bad else {}
        await refused(w.put(w.name("bad"), **{bad["field"]: value}), bad["state"], bad["message"],
                      **detail)  # fmt: skip
    many = case["too_many"]
    with contextlib.suppress(_RolledBack):
        await _fill_and_put(w, many)
    # archive: once, a repeat writing nothing, an unknown name.
    spare = w.name("spare")
    await w.put(spare)
    first_archive = await w.archive(spare)
    assert first_archive == {"name": spare, "state": "archived"}
    assert await w.archive(spare) == first_archive
    assert await w.audits("archive_secret", "name", spare) == case["archive"]["repeat_audit_rows"]
    unknown = case["archive"]["unknown"]
    await refused(w.archive(w.name("never")), unknown["state"], unknown["message"])
    read = case["read"]
    names = [f"n{i}" for i in range(read["too_many_names"])]
    await refused(functions.read_secrets(w.api, w.scope, w.tenant, names), read["state"],
                  read["message"], reason=read["reason"])  # fmt: skip
    assert await functions.read_secrets(w.api, w.scope, w.tenant, []) == {}


async def ceiling_group(w: Walk) -> None:
    case = w.cases["ceiling"]
    request = w.act()
    assert await w.ceiling(case["every"], **request) == {"hosts": case["every"]}
    assert await w.ceiling(case["every"], **request) == {"hosts": case["every"]}
    async with _owner(w.admin, w.scope) as connection:
        written = await connection.fetchval(
            "SELECT count(*) FROM mission_control.audit_row WHERE operation = 'set_host_ceiling' "
            "AND request_id = $1", request["p_request_id"])  # fmt: skip
    assert written == case["repeat_audit_rows"]
    hosts = [f"h{i}.example.com" for i in range(case["patterns"])]
    assert (await w.ceiling(hosts))["hosts"] == hosts
    for bad in case["invalid"]:
        given = bad.get("hosts") or [f"h{i}.example.com" for i in range(bad["count"])]
        await refused(w.ceiling(given), bad["state"], bad["message"], reason=bad["reason"])
    await w.ceiling(case["every"])  # leave the tenant's ceiling `*` for the walks that follow


async def sandbox_group(w: Walk) -> str:
    case = w.cases["sandbox"]
    attempt = await w.attempt()
    sid = sandbox_id(w.tenant, str(attempt["run_id"]), attempt["address"], attempt["attempt"])
    existing = await reads.attempt_sandbox(
        w.unit, w.scope, w.tenant, attempt["run_id"], attempt["address"], attempt["attempt"]
    )
    first = await w.claim(attempt, case["recipe_hash"])
    if not existing:
        assert first["state"] == case["claim"]["state"] and first["created"] is True
    again = await w.claim(attempt, case["recipe_hash"])
    assert again["created"] is case["claim"]["repeat_created"] and again["id"] == sid
    for bad in case["refused"]:
        if bad["case"] == "other_recipe":
            call = w.claim(attempt, case["other_recipe"])
        elif bad["case"] == "no_attempt":
            gone = {"run_id": uuid4(), "address": "nowhere", "attempt": 1}
            call = w.claim(gone, case["recipe_hash"])
        else:
            call = w.claim(attempt, case["recipe_hash"], sid="mc-" + "f" * 32,
                           hosts=("a.example.com",))  # fmt: skip
        await refused(call, bad["state"], bad["message"])
    if first["state"] in ("released", "failed"):
        return sid  # a repeat of the walk on the same stack: the row already moved
    for move in case["moves"]:
        moved = await w.move(sid, move["to"], move["address"])
        assert moved == {"id": sid, "state": move["state"]}
    for bad in case["refused_moves"]:
        await refused(w.move(sid, bad["to"]), bad["state"], bad["message"])
    return sid


async def exit_group(w: Walk, sid: str) -> None:
    case = w.cases["exit"]
    attempt = await w.attempt()
    try:
        pool = AsyncpgLoginPool("mc_exit", w.exit_url) if w.exit_url else None
        if pool is not None:
            async with pool.acquire():
                pass
    except (OSError, asyncpg.PostgresError):
        pool = None
    if pool is None:
        print("exit group: mc_exit has no password yet (MCB-30's process); not walked")
        return
    event = {
        "id": str(uuid4()),
        "sandbox_id": sid,
        "at": datetime.now(UTC).isoformat(),
        "host": "api.other.org",
        "outcome": "ceiling",
        "secrets": [],
        "fixture": False,
    }
    assert await functions.append_exit_events(pool, w.scope, w.tenant, [event]) == 1
    assert await functions.append_exit_events(pool, w.scope, w.tenant, [event]) == 0
    many = [event | {"id": str(uuid4())} for _ in range(case["events_limit"] + 1)]
    await refused(functions.append_exit_events(pool, w.scope, w.tenant, many), "MCA99", "events")
    unknown = [event | {"id": str(uuid4()), "sandbox_id": "mc-" + "e" * 32}]
    await refused(functions.append_exit_events(pool, w.scope, w.tenant, unknown), "MCA99",
                  "events")  # fmt: skip
    # A released row's address is known to the exit no longer.
    assert await functions.read_sandbox_exit(pool, case["address"]) is None
    del attempt
    await pool.close()


async def reads_group(w: Walk) -> None:
    first = w.name("a_page")
    await w.put(first)
    await w.put(w.name("b_page"))
    page = await reads.list_secrets(w.api, w.scope, w.tenant, w.prefix, 1)
    assert len(page) == 1 and page[0].name == first and not hasattr(page[0], "sealed")
    following = await reads.list_secrets(w.api, w.scope, w.tenant, first, 1)
    assert following[0].name == w.name("b_page")
    none = await reads.attempt_sandbox(w.unit, w.scope, w.tenant, uuid4(), "nowhere", 1)
    assert none == []
    orphans = await reads.orphan_sandboxes(w.unit, w.scope, w.tenant, 1)
    assert len(orphans) <= 1
    attempt = await w.attempt()
    old = attempt["settled_at"] < datetime.now(UTC) - timedelta(minutes=10)
    assert not orphans or old


async def tenant_group(w: Walk, sid: str) -> None:
    case = w.cases["tenant"]
    attempt = await w.attempt()
    for other in (uuid4(), None):
        calls = {
            "put_secret": w.put(w.name("t"), p_tenant_id=other),
            "archive_secret": w.archive(w.name("t"), p_tenant_id=other),
            "read_secrets": functions.read_secrets(w.api, w.scope, other, []),
            "set_host_ceiling": w.ceiling(["*"], p_tenant_id=other),
            "claim_sandbox": w.claim(attempt, w.cases["sandbox"]["recipe_hash"], p_tenant_id=other),
            "set_sandbox_state": w.move(sid, "released", p_tenant_id=other),
            "append_exit_events": functions.append_exit_events(w.unit, w.scope, other, []),
        }
        assert sorted(calls) == sorted(case["functions"])
        for name, call in calls.items():
            if name == "append_exit_events":
                call.close()  # mc_unit holds no grant on it; the exit group calls it as mc_exit
                continue
            await refused(call, case["state"], case["message"])


async def _walk(env: dict[str, str]) -> None:
    w = Walk(env)
    try:
        await secret_group(w)
        await ceiling_group(w)
        sid = await sandbox_group(w)
        await reads_group(w)
        await tenant_group(w, sid)
        await exit_group(w, sid)
    finally:
        await w.close()


def run_sandbox_contract_walk(env: dict[str, str]) -> None:
    asyncio.run(_walk(env))
