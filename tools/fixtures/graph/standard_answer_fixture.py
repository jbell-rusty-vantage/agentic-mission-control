"""Seed the pending question allowed by chapter 13, then use the named person's genuine API act."""

from pathlib import Path
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, uuid5

import psycopg

from mission_control_db_contract.disposable import (
    find_admin_url,
    find_superuser_url,
    replace_database,
)

SQL = Path(__file__).resolve().parents[3] / "tests/acceptance/data/standard_answer"


def answer(person, run):
    request_ref = uuid5(NAMESPACE_URL, f"graph-standards/{run}/work/1")
    database = urlsplit(find_admin_url(Path.cwd())).path.lstrip("/")
    with psycopg.connect(
        replace_database(find_superuser_url(Path.cwd()), database), autocommit=True
    ) as conn:
        with conn.transaction():
            row = conn.execute(
                (SQL / "request_reviewer.sql").read_text(encoding="utf-8"), (run,)
            ).fetchone()
            tenant, reviewer = row
            conn.execute((SQL / "bind_tenant.sql").read_text(encoding="utf-8"), (str(tenant),))
            conn.execute(
                (SQL / "insert_request.sql").read_text(encoding="utf-8"),
                (tenant, request_ref, run, reviewer),
            )
    fields = {"request_ref": str(request_ref), "version": 1, "choice": "staff"}
    receipt = person.call("apply_request_answer", fields)["receipt"]
    assert receipt["state"] == "answered"
    assert person.call("apply_request_answer", fields)["receipt"] == receipt
    return {"reviewer": str(reviewer), "request": fields, "receipt": receipt}
