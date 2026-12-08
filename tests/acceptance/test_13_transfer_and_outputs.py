"""Chapter 13 database fault walk on an isolated copy of the preceding schema."""

import base64
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import psycopg
import pytest
from psycopg.types.json import Jsonb
from tests.acceptance.record_batch_walks import operation

from mission_control.domain.engine.canonical_json import hash_bytes, hash_canonical
from mission_control_db_contract.disposable import (
    disposable_database,
    find_superuser_url,
    replace_database,
)
from mission_control_db_contract.install import install
from mission_control_db_contract.upgrade import TARGET, upgrade

SQL = {
    label: statement.strip()
    for part in (Path(__file__).parent / "data" / "output_revision_fixture.sql")
    .read_text(encoding="utf-8")
    .split("-- ")
    if part.strip()
    for label, statement in [part.split("\n", 1)]
}


def test_revision_upgrade_and_racing_intents():
    root = Path(__file__).resolve().parents[2] / "packages/mission-control-db-contract"
    tenant, run, payload = uuid4(), uuid4(), "évidence".encode()
    digest = hash_bytes(payload)
    body = {
        "hash": digest,
        "size": len(payload),
        "media_type": "text/plain",
        "inline": base64.b64encode(payload).decode(),
        "excerpt": None,
        "not_kept": False,
    }

    def batch(name, key, *, historical=False):
        facts = {"name": name, "facts": {}}
        if not historical:
            facts.update(
                request_hash=hash_canonical([name, digest]),
                contract={"hash": hash_canonical(["text"]), "stated": {}, "checks": []},
            )
        common = {"kind": "output_submitted", "key": "submission:" + key}
        return [
            operation({**common, "op": "open", "facts": facts, "body": body}),
            operation({**common, "op": "close", "facts": {}}),
        ]

    def append(conn, identity, ops):
        return conn.execute(
            SQL["append_entries"],
            (run, identity, Jsonb(ops)),
        ).fetchone()[0]

    def scope(conn):
        conn.execute(SQL["scope_client"], (str(tenant),))

    with disposable_database(root) as db:
        install(db, {}, "1.1.5")
        db.execute(
            SQL["seed_tenant"],
            (tenant,),
        )
        db.execute(
            SQL["seed_run"],
            (tenant, run, uuid4(), digest, run, uuid4()),
        )
        db.execute(
            SQL["seed_unit"],
            (tenant, run, digest),
        )
        db.execute(
            SQL["seed_attempt"],
            (tenant, run, digest, digest),
        )
        scope(db)
        append(db, uuid4(), batch("old", "historical", historical=True))
        assert (upgrade(db), upgrade(db)) == ("upgraded", "unchanged")
        old = db.execute(
            SQL["read_historical_body"],
            (run,),
        ).fetchone()
        assert old == (digest, payload)
        assert db.execute(SQL["count_revisions"]).fetchone() == (0,)
        barrier = Barrier(2)

        def contender(name):
            with psycopg.connect(
                replace_database(find_superuser_url(root), db.info.dbname), autocommit=True
            ) as client:
                scope(client)
                client.execute(SQL["work_role"])
                barrier.wait(timeout=20)
                try:
                    append(client, uuid4(), batch(name, "same"))
                except psycopg.Error as error:
                    if error.sqlstate != "MCD01":
                        raise
                    return name, "OUTPUT_KEY_CONFLICT"
                return name, "recorded"

        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = dict(executor.map(contender, ("first", "second")))
        assert sorted(outcomes.values()) == ["OUTPUT_KEY_CONFLICT", "recorded"]
        winner = next(name for name, outcome in outcomes.items() if outcome == "recorded")
        append(db, uuid4(), batch(winner, "same"))
        other_key = uuid4()
        new_ops = batch(winner, "new")
        assert append(db, other_key, new_ops) == append(db, other_key, new_ops)
        rows = db.execute(
            SQL["read_revisions"],
            (run,),
        ).fetchall()
        assert [r[1:] for r in rows] == [(1, digest), (2, digest)]
        assert len({r[0] for r in rows}) == 2
        assert db.execute(SQL["count_outcomes"]).fetchone() == (2,)
        for disposition in ("refused", "cut_short", "declined"):
            fields = {"kind": disposition, "fingerprint": hash_canonical(disposition)}
            kind = "fault"
            if disposition == "refused":
                kind = "output_refused"
                fields = {"name": "missing", "request_hash": hash_canonical(["missing", digest])}
            key = "provider-specific-turn/" + disposition
            ops = [
                operation({"op": "open", "kind": kind, "key": key, "facts": fields}),
                operation({"op": "close", "kind": kind, "key": key, "facts": {}}),
            ]
            for _ in range(2):
                with psycopg.connect(
                    replace_database(find_superuser_url(root), db.info.dbname), autocommit=True
                ) as fresh:
                    scope(fresh)
                    fresh.execute(SQL["work_role"])
                    append(fresh, uuid4(), ops)
        dispositions = db.execute(SQL["read_dispositions"]).fetchall()
        assert dispositions == [
            ("cut_short", 1, 0),
            ("declined", 1, 0),
            ("recorded", 2, 2),
            ("refused", 1, 0),
        ]
        db.execute(
            SQL["mark_settled"],
            (run,),
        )
        with pytest.raises(psycopg.Error) as rejected:
            append(db, uuid4(), batch(winner, "late"))
        assert rejected.value.sqlstate == "MCD05"
        assert db.execute(SQL["count_revisions"]).fetchone() == (2,)
        print(
            json.dumps(
                {
                    "schema": TARGET,
                    "run_id": str(run),
                    "attempt": 1,
                    "address": "write",
                    "stale_attempt": "MCD05",
                    "replayed_dispositions": dispositions,
                    "before_schema": "1.1.5",
                    "reopened_hash": digest,
                    "historical_revision_id": None,
                    "racing_submissions": outcomes,
                    "revision_ids": [str(r[0]) for r in rows],
                    "revision_count": 2,
                }
            )
        )
