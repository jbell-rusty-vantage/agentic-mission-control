"""Read stored legacy manifest submissions for family projections and forks."""

from __future__ import annotations

import asyncio
import json
from typing import Any
from uuid import UUID

import asyncpg

from mission_control.adapters.postgres.documents import PostgresDocumentStore
from mission_control.adapters.postgres.run_control import canonical as mc
from mission_control.application.authoring.manifest_fork_admission import (
    SubmittedManifestConfiguration,
)
from mission_control.domain.execution.contracts import OperationExecutionRequest

_SCOPE = mc.SCOPE


class PostgresManifestSubmissionRepository:
    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def provenance(self, request_scope: str, revision_id: UUID) -> dict[str, Any] | None:
        async with self._pool.acquire() as connection, connection.transaction():
            args = await mc.begin(connection, request_scope)
            row = await connection.fetchrow(
                f"""
                SELECT revision_id, mission_key, chain_id, manifest_digest, manifest_yaml,
                       resolution, created_at, created_by_actor_ref
                FROM mission_control.authoring_provenance
                WHERE {_SCOPE} AND revision_id = $4
                """,
                *args,
                revision_id,
            )
        if row is None:
            return None
        return {
            "revision_id": str(row["revision_id"]),
            "mission_key": row["mission_key"],
            "chain_id": str(row["chain_id"]) if row["chain_id"] else None,
            "manifest_digest": row["manifest_digest"],
            "manifest_yaml": row["manifest_yaml"],
            "resolution": mc.load(row["resolution"]),
            "created_at": row["created_at"].isoformat(),
            "actor_ref": row["created_by_actor_ref"],
        }

    async def head_run(self, request_scope: str, mission_id: UUID) -> str | None:
        """The run of the mission's scheduling head revision (pending first)."""

        async with self._pool.acquire() as connection, connection.transaction():
            args = await mc.begin(connection, request_scope)
            value = await connection.fetchval(
                f"""
                SELECT run.run_key FROM mission_control.mission_run AS run
                JOIN mission_control.mission AS mission
                  ON mission.mission_id = run.mission_id
                 AND mission.installation_id = run.installation_id
                 AND mission.application_id = run.application_id
                 AND mission.tenant_id = run.tenant_id
                WHERE {mc.scoped("run")} AND run.mission_id = $4
                  AND run.revision_id = mission.scheduling_head_revision_id
                ORDER BY (run.phase = 'pending') DESC, run.created_at DESC
                LIMIT 1
                """,
                *args,
                mission_id,
            )
        return str(value) if value is not None else None

    async def run_subscriptions(self, request_scope: str, run_key: str) -> dict[str, Any] | None:
        """The run's mission, revision and the ``controls`` of its committed definition."""

        async with self._pool.acquire() as connection, connection.transaction():
            args = await mc.begin(connection, request_scope)
            row = await connection.fetchrow(
                f"""
                SELECT run.run_id, run.mission_id, run.revision_id, snapshot.definition
                FROM mission_control.mission_run AS run
                JOIN mission_control.mission_revision AS revision
                  ON revision.revision_id = run.revision_id
                 AND revision.installation_id = run.installation_id
                 AND revision.application_id = run.application_id
                 AND revision.tenant_id = run.tenant_id
                JOIN mission_control.definition_snapshot AS snapshot
                  ON snapshot.definition_snapshot_id = revision.definition_snapshot_id
                 AND snapshot.installation_id = revision.installation_id
                 AND snapshot.application_id = revision.application_id
                 AND snapshot.tenant_id = revision.tenant_id
                WHERE {mc.scoped("run")} AND run.run_key = $4
                """,
                *args,
                run_key,
            )
        if row is None:
            return None
        definition = mc.load(row["definition"])
        return {
            "run_uuid": row["run_id"],
            "mission_id": row["mission_id"],
            "revision_id": row["revision_id"],
            "definition": definition if isinstance(definition, dict) else {},
        }

    async def submitted_configurations(
        self,
        request_scope: str,
        configuration_digest: str,
    ) -> tuple[SubmittedManifestConfiguration, ...]:
        """Only actual atomic manifest submissions, scoped and pinned to the exact ERC."""
        async with self._pool.acquire() as connection, connection.transaction():
            args = await mc.begin(connection, request_scope)
            rows = await connection.fetch(
                f"""
                SELECT run.run_key, origin.created_by_actor_ref AS actor_ref,
                       program.created_by_actor_ref AS program_actor_ref,
                       origin.manifest_digest, program.program, program.program_digest
                FROM mission_control.mission_run AS run
                JOIN mission_control.compiled_program AS program
                  ON program.revision_id = run.revision_id
                 AND program.installation_id = run.installation_id
                 AND program.application_id = run.application_id
                 AND program.tenant_id = run.tenant_id
                JOIN mission_control.authoring_provenance AS origin
                  ON origin.revision_id = run.revision_id
                 AND origin.installation_id = run.installation_id
                 AND origin.application_id = run.application_id
                 AND origin.tenant_id = run.tenant_id
                WHERE {mc.scoped("run")}
                  AND program.program_schema_version = 'mc.manifest-compiled-program/1'
                  AND program.program->>'effective_configuration_digest' = $4
                ORDER BY run.run_key LIMIT 2
                """,
                *args,
                configuration_digest,
            )
        return tuple(
            SubmittedManifestConfiguration(
                run_id=row["run_key"],
                actor_id=row["actor_ref"],
                program_actor_id=row["program_actor_ref"],
                manifest_digest=row["manifest_digest"],
                program=mc.load(row["program"]),
                program_digest=row["program_digest"],
            )
            for row in rows
        )

    async def runtime_templates(
        self, request_scope: str, reference: str
    ) -> tuple[OperationExecutionRequest, ...]:
        documents = PostgresDocumentStore(self._pool)
        groups = await asyncio.gather(
            *(
                documents.list(request_scope=request_scope, contract=contract)
                for contract in ("stagegraph.template/1", "goal.template/1")
            )
        )
        operations = []
        for group in groups:
            for document in group:
                binding, _ = json.loads(document.identity)
                if binding != reference:
                    continue
                template = OperationExecutionRequest.model_validate(document.payload)
                if template.request_scope != request_scope:
                    raise ValueError("native template differs from admitted run scope")
                operations.append(template)
        return tuple(operations)
