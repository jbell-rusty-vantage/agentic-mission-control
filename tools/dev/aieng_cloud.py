"""Read-only AI Engineer operator commands. See docs/AI-ENGINEER-CLOUD.md."""

import argparse
import asyncio
import hashlib
import os
import re
import sys
from datetime import timedelta
from urllib.parse import quote
from uuid import UUID

import httpx
import planes
from temporalio.api.enums.v1 import EventType
from temporalio.client import Client
from temporalio.service import RPCError

from mission_control.domain.engine.temporal_names import derive_run_workflow_id

APP = "ai-engineer"
DB = "aieng-db"
STORAGE = "aieng-storage"
RELEASE = "SELECT current_user, api.database_release()"
ARTIFACT = (
    "SELECT storage_bucket, object_path, sha256, size_bytes, storage_state "
    "FROM orchestration.artifact WHERE id = %s"
)


def required(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise ValueError(f"set {name} for the AI Engineer profile")
    return value


async def temporal(run: UUID, limit: int) -> dict:
    installation = required("AIENG_MC_INSTALLATION")
    if "/" in installation:
        raise ValueError("AIENG_MC_INSTALLATION must be the installation name")
    namespace = required("TEMPORAL_CLOUD_NAMESPACE")
    client = await Client.connect(
        required("TEMPORAL_CLOUD_ADDRESS"),
        namespace=namespace,
        api_key=required("TEMPORAL_CLOUD_API_KEY"),
        tls=True,
    )
    workflow = derive_run_workflow_id(installation, APP, run)
    info = await client.get_workflow_handle(workflow).describe(rpc_timeout=timedelta(seconds=15))
    handle = client.get_workflow_handle(workflow, run_id=info.run_id)
    events = []
    async for event in handle.fetch_history_events(page_size=limit):
        events.append(
            {
                "id": event.event_id,
                "type": EventType.Name(event.event_type),
                "time": event.event_time.ToJsonString(),
            }
        )
        if len(events) == limit:
            break
    return {
        "namespace": namespace,
        "workflow_id": workflow,
        "execution_id": info.run_id,
        "status": info.status.name if info.status else None,
        "worker_queue": info.task_queue,
        "history_length_at_describe": info.history_length,
        "events": events,
    }


def read_artifact(client: httpx.Client, storage: dict, row: list) -> dict:
    bucket, path, expected, size, state = row
    buckets = [
        *storage["protected_buckets"],
        *storage["disposable_buckets"],
        *storage["other_buckets"],
    ]
    if state != "available" or bucket not in buckets:
        raise ValueError("artifact must be available in a registered AI Engineer bucket")
    if not path or any(part in {"", ".", ".."} for part in path.split("/")):
        raise ValueError("invalid registered object path")
    if not re.fullmatch("[0-9a-f]{64}", expected):
        raise ValueError("invalid registered SHA-256")
    url = f"{storage['url']}/storage/v1/object/authenticated/{quote(bucket, safe='')}/{quote(path)}"
    headers = {
        "apikey": required("AIENG_DB_PUBLISHABLE_KEY"),
        "Authorization": "Bearer " + required("AIENG_STORAGE_ACCESS_TOKEN"),
    }
    digest = hashlib.sha256()
    count = 0
    with client.stream("GET", url, headers=headers, follow_redirects=False) as response:
        if response.status_code != 200:
            raise ValueError(f"authenticated Storage GET returned HTTP {response.status_code}")
        for chunk in response.iter_bytes():
            count += len(chunk)
            digest.update(chunk)
    actual = digest.hexdigest()
    return {
        "bucket": bucket,
        "object": path,
        "bytes": count,
        "sha256": actual,
        "registered_sha256": expected,
        "registered_bytes": size,
        "verified": actual == expected and (size is None or count == size),
    }


def main() -> int:
    parser = argparse.ArgumentParser(prog="./dev aieng", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("profile", help="show named targets and required settings offline")
    sub.add_parser("db", help="show the remote project, connected role and installed release")
    history = sub.add_parser("temporal", help="describe a run and inspect its first history events")
    history.add_argument("run_id", type=UUID)
    history.add_argument("--limit", type=int, default=25)
    artifact = sub.add_parser("artifact", help="verify registered artifact bytes by UUID")
    artifact.add_argument("artifact_id", type=UUID)
    args = parser.parse_args()
    try:
        reg = planes.load()
        project = reg.plane(DB)["project_ref"]
        storage = reg.plane(STORAGE)
        if (
            storage["parent"] != DB
            or storage["project_ref"] != project
            or storage["url"] != f"https://{project}.supabase.co"
        ):
            raise ValueError("database and Storage targets disagree in the plane registry")
        if args.command == "profile":
            planes.emit(
                {
                    "application": APP,
                    "project": project,
                    "database_plane": DB,
                    "storage_plane": STORAGE,
                    "storage_url": storage["url"],
                    "temporal_namespace": os.getenv("TEMPORAL_CLOUD_NAMESPACE"),
                    "installation": os.getenv("AIENG_MC_INSTALLATION"),
                    "setup": "docs/AI-ENGINEER-CLOUD.md",
                }
            )
            return 0
        if args.command == "temporal":
            if not 1 <= args.limit <= 200:
                parser.error("--limit must be between 1 and 200")
            planes.emit(asyncio.run(asyncio.wait_for(temporal(args.run_id, args.limit), 30)))
            return 0
        args.plane, args.role, args.yes_remote = DB, "reader", False
        verified = True

        def inspect(session: planes.Session) -> dict:
            nonlocal verified
            if args.command == "db":
                _, rows, _, _ = session.rows(RELEASE)
                role, release = rows[0]
                return {"project_ref": project, "effective_role": role, "contract": release}
            _, rows, _, _ = session.rows(ARTIFACT, (args.artifact_id,))
            if not rows:
                raise ValueError("artifact does not exist or is not visible to the reader")
            with httpx.Client(timeout=30) as client:
                result = read_artifact(client, storage, rows[0])
            verified = result["verified"]
            return {"project_ref": project, "artifact_id": str(args.artifact_id), **result}

        code = planes._run(
            reg,
            args,
            "aieng " + args.command,
            RELEASE if args.command == "db" else ARTIFACT,
            inspect,
        )
        return code if verified else 1
    except planes.PlaneError as error:
        print(f"dev: {error.message}\n  fix: {error.fix}", file=sys.stderr)
        return error.exit_code
    except RPCError as error:
        print(
            f"dev: Temporal returned {error.status.name}; "
            "check the namespace, installation, run ID and key permissions",
            file=sys.stderr,
        )
        return 1
    except (ValueError, TimeoutError, RuntimeError, httpx.RequestError) as error:
        detail = str(error) if isinstance(error, ValueError) else type(error).__name__
        print(f"dev: {detail}; see docs/AI-ENGINEER-CLOUD.md", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
