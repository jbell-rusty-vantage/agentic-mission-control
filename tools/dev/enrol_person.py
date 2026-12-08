"""Issue a one-time enrollment link for a new, scoped person on a disposable installation."""

import argparse
import asyncio
import hashlib
import secrets
from pathlib import Path
from uuid import UUID, uuid5

import yaml

from mission_control.adapters.postgres.scope import AsyncpgLoginPool
from mission_control.adapters.postgres.wrappers.functions import issue_person_enrolment
from mission_control_db_contract.disposable import find_admin_url, read_stack_file


def invite(root: Path, name: str, operations: list[str], items: list[str]) -> tuple[UUID, str]:
    env = read_stack_file(root, "local.env")
    seed = yaml.safe_load(Path(env["MC_INSTALLATION_FILE"]).read_bytes())
    tenant = UUID(seed["tenant"]["id"])
    issuer = env.get("MC_ISSUER") or "mc:" + seed["installation"]
    person = uuid5(tenant, "enrol-person:" + name)
    token = secrets.token_urlsafe(32)

    async def register() -> bool:
        pool = AsyncpgLoginPool("mc_admin", find_admin_url(root), role="mc_installation")
        try:
            return bool(
                await issue_person_enrolment(
                    pool,
                    tenant,
                    person,
                    issuer,
                    name,
                    sorted(set(operations)),
                    sorted(set(items)),
                    hashlib.sha256(token.encode()).hexdigest(),
                )
            )
        finally:
            await pool.close()

    if not asyncio.run(register()):
        raise ValueError(
            "Enrollment requires a new or unenrolled scoped person with the original grant"
        )
    return person, env["MC_PAGES_ORIGIN"] + "/enrol/" + token


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    parser.add_argument("--operation", action="append", required=True)
    parser.add_argument("--catalog-item", action="append", default=[])
    args = parser.parse_args()
    print(invite(Path.cwd(), args.name, args.operation, args.catalog_item)[1])
