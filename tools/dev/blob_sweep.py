"""Reconcile Mission Control's blob rows with object storage, through Custody itself.

    python -m tools.dev.blob_sweep [--digest-file FILE]

Reads every blob the tenant's database lists as `present` (from `--digest-file`, one digest a
line, or from standard input) with `BlobCustody.get`, which re-hashes the bytes and marks a blob
whose bytes are missing or wrong as `lost`; a later write of the same content then stores the
bytes again. Needed once on 2026-12-10, after a fresh local stack had removed the object storage
under a shared database. Prints counts: present, lost.
"""

import argparse
import asyncio
import sys
from pathlib import Path
from uuid import UUID

import yaml

from mission_control.adapters.postgres.scope import AsyncpgLoginPool
from mission_control.application.ports.blob_custody_port import BlobLost
from mission_control.bootstrap.process_settings import read_settings
from mission_control.bootstrap.serving import object_storage_of
from mission_control.domain.surface.edge_types import TenantId

ROOT = Path(__file__).resolve().parents[2]


def stack_env() -> dict[str, str]:
    env: dict[str, str] = {}
    text = (ROOT / "deployments/local/.generated/local.env").read_text(encoding="utf-8")
    for line in text.splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            env[key.strip()] = value.strip()
    return env


async def sweep(digests: list[str]) -> dict[str, int]:
    settings = read_settings("api", stack_env())
    installation = yaml.safe_load(settings.path("MC_INSTALLATION_FILE").read_text(encoding="utf-8"))
    tenant = TenantId(UUID(installation["tenant"]["id"]))
    pool = AsyncpgLoginPool("mc_api", settings.login_url("mc_api"))
    custody, _, close = object_storage_of("api", settings, pool)
    counts = {"present": 0, "lost": 0}
    try:
        for digest in digests:
            try:
                await custody.get(tenant, digest)
                counts["present"] += 1
            except BlobLost:
                counts["lost"] += 1
    finally:
        await close()
        await pool.close()
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--digest-file", type=Path)
    args = parser.parse_args()
    source = (
        args.digest_file.read_text(encoding="utf-8") if args.digest_file else sys.stdin.read()
    )
    digests = [line.strip() for line in source.splitlines() if line.strip().startswith("sha256:")]
    print(asyncio.run(sweep(digests)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
