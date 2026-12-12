"""10, 18.5: section 8's functions and reads, group by group, on the logins each names.

Run by `test_10_sandbox_and_environment.py` (file 1) from
`data/10_sandbox_and_environment_functions.yaml` (file 3), through 01's wrappers with the tenant's
scope; the exit's two functions on `mc_exit` (MCB-30's login), while the walk's own sandbox row
runs at a test address. The rows are claimed for attempts the walk makes as `mc_owner`. The 500 rows
of `too_many` are made as `mc_owner` inside a transaction that is rolled back after the refusal.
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


def _json(value: object) -> dict:
    """A jsonb column, whether the session's codec decoded it or not."""
    return json.loads(value) if isinstance(value, (str, bytes)) else dict(value)  # type: ignore[call-overload]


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
        self.exit = AsyncpgLoginPool("mc_exit", env["MC_DATABASE_URL_EXIT"])
        self.prefix = "w" + uuid4().hex[:8]
        self.settled = datetime.now(UTC)
        self.cases = yaml.safe_load(CASES.read_text(encoding="utf-8"))

    def name(self, word: str) -> str:
        return f"{self.prefix}_{word}"

    def act(self, operation: str) -> dict[str, object]:
        return {
            "p_operation": operation,
            "p_audit_id": uuid4(),
            "p_subject_id": self.person,
            "p_actor_chain": [{"kind": "person", "principal": str(self.person)}],
            "p_authority": {"grant": "owner"},
            "p_request_id": str(uuid4()),
        }

    def put(self, name: str, hosts=("keyed.fixture.test",), **changes):
        args = {"p_tenant_id": self.tenant, "p_name": name, "p_sealed": SEALED, "p_key_id": "k1",
                "p_hosts": list(hosts)} | self.act("access_secret_put") | changes  # fmt: skip
        return functions.put_secret(self.api, self.scope, **args)

    def archive(self, name: str, **changes):
        args = (
            {"p_tenant_id": self.tenant, "p_name": name}
            | self.act("access_secret_archive")
            | changes
        )
        return functions.archive_secret(self.api, self.scope, **args)

    def ceiling(self, hosts, **changes):
        args = (
            {"p_tenant_id": self.tenant, "p_hosts": list(hosts)}
            | self.act("access_host_ceiling_set")
            | changes
        )
        return functions.set_host_ceiling(self.api, self.scope, **args)

    async def audits(self, operation: str, key: str, value: object) -> int:
        async with _owner(self.admin, self.scope) as connection:
            rows = await connection.fetch(
                "SELECT inputs FROM mission_control.audit_row WHERE operation = $1", operation
            )
        return sum(_json(r["inputs"]).get(key) == value for r in rows)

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
        for pool in (self.api, self.unit, self.exit, self.admin):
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
                "SELECT mission_control.put_secret($1,$2,$3,'k1',ARRAY['a.example.com'],"
                "'access_secret_put',$4,$5,$6::jsonb,'{\"grant\":\"owner\"}'::jsonb,$7)",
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
    assert (
        await w.audits("access_secret_archive", "name", spare)
        == case["archive"]["repeat_audit_rows"]
    )
    unknown = case["archive"]["unknown"]
    await refused(w.archive(w.name("never")), unknown["state"], unknown["message"])
    read = case["read"]
    names = [f"n{i}" for i in range(read["too_many_names"])]
    await refused(functions.read_secrets(w.api, w.scope, w.tenant, names), read["state"],
                  read["message"], reason=read["reason"])  # fmt: skip
    assert await functions.read_secrets(w.api, w.scope, w.tenant, []) == {}


async def ceiling_group(w: Walk) -> None:
    case = w.cases["ceiling"]
    request = w.act("access_host_ceiling_set")
    assert await w.ceiling(case["every"], **request) == {"hosts": case["every"]}
    assert await w.ceiling(case["every"], **request) == {"hosts": case["every"]}
    async with _owner(w.admin, w.scope) as connection:
        written = await connection.fetchval(
            "SELECT count(*) FROM mission_control.audit_row "
            "WHERE operation = 'access_host_ceiling_set' AND request_id = $1",
            request["p_request_id"])  # fmt: skip
    assert written == case["repeat_audit_rows"]
    hosts = [f"h{i}.example.com" for i in range(case["patterns"])]
    assert (await w.ceiling(hosts))["hosts"] == hosts
    for bad in case["invalid"]:
        given = bad.get("hosts") or [f"h{i}.example.com" for i in range(bad["count"])]
        await refused(w.ceiling(given), bad["state"], bad["message"], reason=bad["reason"])
    await w.ceiling(case["every"])  # leave the tenant's ceiling `*` for the walks that follow


async def free_attempts(w: Walk, count: int) -> list[asyncpg.Record]:
    """Attempts that claimed no sandbox, made as `mc_owner`: each a copy of the oldest settled
    attempt under the next attempt number of its unit. Every agent attempt of a run claims its own
    sandbox (FV-D263), so a stack holds none to spare; the copy is settled, as the original was."""
    made = []
    async with _owner(w.admin, w.scope) as connection:
        for _ in range(count):
            made.append(await connection.fetchrow(
                "INSERT INTO mission_control.unit_attempt SELECT (jsonb_populate_record("
                "NULL::mission_control.unit_attempt, to_jsonb(a) || jsonb_build_object('attempt', "
                "(SELECT max(b.attempt) + 1 FROM mission_control.unit_attempt AS b "
                "WHERE b.run_id = a.run_id AND b.address = a.address)))).* "
                "FROM mission_control.unit_attempt AS a WHERE a.settled_at IS NOT NULL "
                "ORDER BY a.settled_at LIMIT 1 "
                "RETURNING run_id, address, attempt, settled_at"))  # fmt: skip
    assert all(made), "the walk needs one settled unit attempt (run 03's F0 first)"
    return made


async def sandbox_row(w: Walk, sid: str) -> asyncpg.Record:
    async with _owner(w.admin, w.scope) as connection:
        row = await connection.fetchrow(
            "SELECT state, exit_address::text AS address, started_at, released_at "
            "FROM mission_control.sandbox WHERE id = $1", sid)  # fmt: skip
    assert row is not None
    return row


def sid_of(w: Walk, attempt) -> str:
    return sandbox_id(w.tenant, str(attempt["run_id"]), attempt["address"], attempt["attempt"])


async def sandbox_group(w: Walk) -> tuple[str, str]:
    """Claims two sandboxes; returns them, both `starting`."""
    case = w.cases["sandbox"]
    attempt, second = await free_attempts(w, 2)
    sid = sid_of(w, attempt)
    first = await w.claim(attempt, case["recipe_hash"])
    assert first.items() >= {"id": sid, "state": case["claim"]["state"], "created": True}.items()
    again = await w.claim(attempt, case["recipe_hash"])
    assert again["created"] is case["claim"]["repeat_created"] and again["id"] == sid
    for bad in case["refused"]:
        if bad["case"] == "other_recipe":
            call = w.claim(attempt, case["other_recipe"])
        elif bad["case"] == "no_attempt":
            gone = {"run_id": uuid4(), "address": "nowhere", "attempt": 1}
            call = w.claim(gone, case["recipe_hash"])
        else:
            call = w.claim(second, case["recipe_hash"], hosts=("a.example.com",))
        await refused(call, bad["state"], bad["message"])
    other = await w.claim(second, case["recipe_hash"], network="networked",
                          hosts=("a.example.com",))  # fmt: skip
    assert other["created"] is True
    w.settled = attempt["settled_at"]
    return sid, other["id"]


async def moves_and_exit(w: Walk, sid: str, newer: str) -> None:
    """set_sandbox_state's moves, and the exit's two functions on `mc_exit` while a row runs."""
    case, exits = w.cases["sandbox"], w.cases["exit"]
    address = exits["address"]
    moves = case["moves"]
    assert await w.move(sid, moves[0]["to"], address) == {"id": sid, "state": "running"}
    started = (await sandbox_row(w, sid))["started_at"]
    assert started is not None
    assert await w.move(sid, moves[1]["to"], address) == {"id": sid, "state": "running"}
    assert (await sandbox_row(w, sid))["started_at"] == started
    # orphan_sandboxes: a running row of an attempt settled more than ten minutes ago.
    orphans = {row.id for row in await reads.orphan_sandboxes(w.unit, w.scope, w.tenant, 500)}
    old = w.settled < datetime.now(UTC) - timedelta(minutes=w.cases["reads"]["orphan_minutes"])
    assert (sid in orphans) is old, (sid, w.settled)
    seen = await functions.read_sandbox_exit(w.exit, address)
    assert seen["id"] == sid and str(seen["tenant_id"]) == str(w.tenant), seen
    await w.move(newer, "running", address)  # the newer address_at at the same address wins
    assert (await functions.read_sandbox_exit(w.exit, address))["id"] == newer
    event = {
        "id": str(uuid4()),
        "sandbox_id": sid,
        "at": datetime.now(UTC).isoformat(),
        "host": "api.other.org",
        "outcome": "ceiling",
        "secrets": [],
        "fixture": False,
    }
    append = functions.append_exit_events
    assert await append(w.exit, w.scope, w.tenant, [event]) == 1
    assert await append(w.exit, w.scope, w.tenant, [event]) == 0
    async with _owner(w.admin, w.scope) as connection:
        written = await connection.fetchval(
            "SELECT outcome FROM mission_control.exit_event WHERE id = $1", UUID(event["id"])
        )
    assert written == "ceiling"
    many = [event | {"id": str(uuid4())} for _ in range(exits["events_limit"] + 1)]
    unknown = [event | {"id": str(uuid4()), "sandbox_id": "mc-" + "e" * 32}]
    for bad in exits["refused"]:
        given = many if bad["case"] == "too_many" else unknown
        await refused(append(w.exit, w.scope, w.tenant, given), bad["state"], bad["message"])
    for move in moves[2:]:
        assert await w.move(sid, move["to"], move["address"]) == {"id": sid, "state": move["state"]}
        row = await sandbox_row(w, sid)
        assert row["address"] is None and row["state"] == move["state"]
    assert (await sandbox_row(w, sid))["released_at"] is not None
    await w.move(newer, "released")
    assert await functions.read_sandbox_exit(w.exit, address) is None  # released: no address
    for bad in case["refused_moves"]:
        await refused(w.move(sid, bad["to"]), bad["state"], bad["message"])


async def reads_group(w: Walk, sid: str) -> None:
    first = w.name("a_page")
    await w.put(first)
    await w.put(w.name("b_page"))
    page = await reads.list_secrets(w.api, w.scope, w.tenant, w.prefix, 1)
    assert len(page) == 1 and page[0].name == first and not hasattr(page[0], "sealed")
    following = await reads.list_secrets(w.api, w.scope, w.tenant, first, 1)
    assert following[0].name == w.name("b_page")
    none = await reads.attempt_sandbox(w.unit, w.scope, w.tenant, uuid4(), "nowhere", 1)
    assert none == []
    orphans = {row.id for row in await reads.orphan_sandboxes(w.unit, w.scope, w.tenant, 500)}
    assert sid not in orphans  # released


async def tenant_group(w: Walk, sid: str) -> None:
    case = w.cases["tenant"]
    (attempt,) = await free_attempts(w, 1)
    for other in (uuid4(), None):
        calls = {
            "put_secret": w.put(w.name("t"), p_tenant_id=other),
            "archive_secret": w.archive(w.name("t"), p_tenant_id=other),
            "read_secrets": functions.read_secrets(w.api, w.scope, other, []),
            "set_host_ceiling": w.ceiling(["*"], p_tenant_id=other),
            "claim_sandbox": w.claim(attempt, w.cases["sandbox"]["recipe_hash"], p_tenant_id=other),
            "set_sandbox_state": w.move(sid, "released", p_tenant_id=other),
            "append_exit_events": functions.append_exit_events(w.exit, w.scope, other, []),
        }
        assert sorted(calls) == sorted(case["functions"])
        for call in calls.values():
            await refused(call, case["state"], case["message"])


async def _walk(env: dict[str, str]) -> None:
    w = Walk(env)
    try:
        await secret_group(w)
        await ceiling_group(w)
        sid, newer = await sandbox_group(w)
        await moves_and_exit(w, sid, newer)
        await reads_group(w, sid)
        await tenant_group(w, sid)
    finally:
        await w.close()


def run_sandbox_contract_walk(env: dict[str, str]) -> None:
    asyncio.run(_walk(env))
