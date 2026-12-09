"""A wrapper for each named read: `run_read` with the read's text. Generated; never edited."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from mission_control.adapters.postgres.scope import LoginPool, Scope, run_read
from mission_control.adapters.postgres.wrappers import row_types

JsonValue = Any

APPROVAL_VIEW = (
    "-- 04-launch, section 8, Read `approval_view.sql`: one approval of the tenant, its state effective at now, at most one row.\n"
    "-- parameters: p_approval_id uuid\n"
    "SELECT a.id AS approval_id,\n"
    "       a.kind,\n"
    "       mission_control.approval_effective_state(a.kind, a.state, a.lapses_at, now()) AS state,\n"
    "       a.state AS stored_state,\n"
    "       a.run_id,\n"
    "       a.workflow_id,\n"
    "       a.configuration_hash,\n"
    "       a.plan_hash,\n"
    "       a.renderer_version,\n"
    "       a.short_code,\n"
    "       a.opened_at,\n"
    "       a.lapses_at,\n"
    "       a.answered_by,\n"
    "       a.answered_at,\n"
    "       a.answer,\n"
    "       a.used_at,\n"
    "       a.revoked_by,\n"
    "       a.revoked_at\n"
    "FROM mission_control.approval a\n"
    "WHERE a.id = $1::uuid"
)


async def approval_view(
    pool: LoginPool, scope: Scope, p_approval_id: UUID | None
) -> list[row_types.ApprovalViewRow]:
    """reads/approval_view.sql."""
    rows = await run_read(pool, scope, APPROVAL_VIEW, (p_approval_id,))
    return [row_types.ApprovalViewRow(**row) for row in rows]


ATTEMPT_OUTPUTS = (
    "-- 07-record, section 8, Read `attempt_outputs.sql`: for each output name of the attempt's `closed` `output_submitted` entries in every session of the attempt, the row with the largest position.\n"
    "-- parameters: run_id uuid, unit_address text, attempt integer\n"
    "SELECT DISTINCT ON (e.facts ->> 'name')\n"
    "       (e.facts ->> 'name')::text AS name,\n"
    "       e.body_hash AS hash,\n"
    "       e.body_size AS size,\n"
    "       e.body_media_type AS media_type,\n"
    "       (e.facts -> 'facts')::jsonb AS facts,\n"
    "       rev.revision_id::text AS revision_id,\n"
    "       rev.revision AS revision\n"
    "FROM mission_control.entry AS e\n"
    "LEFT JOIN mission_control.output_revision rev ON rev.revision_id = e.id\n"
    "WHERE e.run_id = $1::uuid\n"
    "  AND e.unit_address = $2::text\n"
    "  AND e.attempt = $3::integer\n"
    "  AND e.kind = 'output_submitted'\n"
    "  AND e.state = 'closed'\n"
    "ORDER BY e.facts ->> 'name', e.position DESC NULLS LAST"
)


async def attempt_outputs(
    pool: LoginPool,
    scope: Scope,
    run_id: UUID | None,
    unit_address: str | None,
    attempt: int | None,
) -> list[row_types.AttemptOutputsRow]:
    """reads/attempt_outputs.sql."""
    rows = await run_read(pool, scope, ATTEMPT_OUTPUTS, (run_id, unit_address, attempt))
    return [row_types.AttemptOutputsRow(**row) for row in rows]


ATTEMPT_SANDBOX = (
    "-- 10-sandbox-and-environment, section 8, Read `attempt_sandbox.sql`: the sandbox of one unit attempt, for `teardown` (R-10-12).\n"
    "-- parameters: tenant_id uuid, run_id uuid, unit_address text, attempt integer\n"
    "SELECT id, provider, state\n"
    "FROM mission_control.sandbox\n"
    "WHERE tenant_id = $1::uuid AND run_id = $2::uuid AND unit_address = $3::text AND attempt = $4::integer"
)


async def attempt_sandbox(
    pool: LoginPool,
    scope: Scope,
    tenant_id: UUID | None,
    run_id: UUID | None,
    unit_address: str | None,
    attempt: int | None,
) -> list[row_types.AttemptSandboxRow]:
    """reads/attempt_sandbox.sql."""
    rows = await run_read(pool, scope, ATTEMPT_SANDBOX, (tenant_id, run_id, unit_address, attempt))
    return [row_types.AttemptSandboxRow(**row) for row in rows]


BLOB_STATE = (
    "-- 07-record, section 8, Read `blob_state.sql`: one row or none, for the transaction's tenant: `state text`, `size bigint`, `media_type text`, `data_class text`, `outside boolean`.\n"
    "-- parameters: hash text\n"
    "SELECT b.state, b.size, b.media_type, b.data_class, b.outside\n"
    "FROM mission_control.blob AS b\n"
    "WHERE b.tenant_id = mission_control.current_tenant()\n"
    "  AND b.hash = $1::text"
)


async def blob_state(
    pool: LoginPool, scope: Scope, hash_: str | None
) -> list[row_types.BlobStateRow]:
    """reads/blob_state.sql."""
    rows = await run_read(pool, scope, BLOB_STATE, (hash_,))
    return [row_types.BlobStateRow(**row) for row in rows]


CHECK_RESULT_BY_LOCK = (
    "-- 03-manifest-and-compiler, section 8, Read `check_result_by_lock.sql`: the passing check result that the operation `submit` names by its lock's hash, for one workflow.\n"
    "-- parameters: tenant_id uuid, lock_hash text, workflow_id uuid, manifest_hash text, caller_id uuid\n"
    "SELECT id, tenant_id, workflow_id, manifest_hash, result_hash, release, catalog_generation, provider_table_version,\n"
    "       outcome, refusals, open_items, warnings, forecast_hash, lock_hash, subject_id, actor_chain, authority,\n"
    "       recorded_at\n"
    "FROM mission_control.check_result\n"
    "WHERE tenant_id = $1::uuid AND lock_hash = $2::text AND workflow_id = $3::uuid AND outcome = 'passed'\n"
    "  AND ($5::uuid IS NULL OR (actor_chain->-1->>'principal')::uuid = $5::uuid)\n"
    "ORDER BY (manifest_hash = $4::text) DESC, recorded_at DESC, id\n"
    "LIMIT 1"
)


async def check_result_by_lock(
    pool: LoginPool,
    scope: Scope,
    tenant_id: UUID | None,
    lock_hash: str | None,
    workflow_id: UUID | None,
    manifest_hash: str | None,
    caller_id: UUID | None,
) -> list[row_types.CheckResultByLockRow]:
    """reads/check_result_by_lock.sql."""
    rows = await run_read(
        pool,
        scope,
        CHECK_RESULT_BY_LOCK,
        (tenant_id, lock_hash, workflow_id, manifest_hash, caller_id),
    )
    return [row_types.CheckResultByLockRow(**row) for row in rows]


CHECK_RESULT_BY_MANIFEST = (
    "-- 03-manifest-and-compiler, section 8, Read `check_result_by_manifest.sql`: the check results of one manifest's bytes, newest first.\n"
    "-- parameters: tenant_id uuid, manifest_hash text, row_limit int\n"
    "SELECT id, tenant_id, workflow_id, manifest_hash, result_hash, release, catalog_generation, provider_table_version,\n"
    "       outcome, refusals, open_items, warnings, forecast_hash, lock_hash, subject_id, actor_chain, authority,\n"
    "       recorded_at\n"
    "FROM mission_control.check_result\n"
    "WHERE tenant_id = $1::uuid AND manifest_hash = $2::text\n"
    "ORDER BY recorded_at DESC, id\n"
    "LIMIT $3::int"
)


async def check_result_by_manifest(
    pool: LoginPool,
    scope: Scope,
    tenant_id: UUID | None,
    manifest_hash: str | None,
    row_limit: int | None,
) -> list[row_types.CheckResultByManifestRow]:
    """reads/check_result_by_manifest.sql."""
    rows = await run_read(
        pool, scope, CHECK_RESULT_BY_MANIFEST, (tenant_id, manifest_hash, row_limit)
    )
    return [row_types.CheckResultByManifestRow(**row) for row in rows]


ENTRIES_BY_KEY = (
    "-- 07-record, section 8, Read `entries_by_key.sql`: one row for each key of $3 that the session log holds, found by `key_hash` and confirmed by `key`, in `seq` order.\n"
    "-- parameters: run_id uuid, session_address text, keys text[]\n"
    "SELECT e.run_id, e.unit_address, e.attempt, e.session, e.sub, e.address, e.seq, e.key, e.position, e.kind,\n"
    "       e.kind_version, e.state, e.time, e.actor, e.facts, e.body_hash, e.body_size, e.body_media_type,\n"
    "       e.body_inline, e.excerpt, e.not_kept, e.uses, e.after_point, e.cause, e.trust, e.data_class, e.level,\n"
    "       e.level_note, e.terms, e.filled_in, e.reopened, e.abandoned_reason, e.recorded_at,\n"
    "       (CASE WHEN e.body_hash IS NULL THEN NULL\n"
    "             WHEN e.not_kept THEN 'not_kept'\n"
    "             WHEN e.body_inline IS NOT NULL THEN 'present'\n"
    "             ELSE coalesce(b.state, 'lost') END)::text AS body_state\n"
    "FROM mission_control.entry AS e\n"
    "LEFT JOIN mission_control.blob AS b ON b.tenant_id = e.tenant_id AND b.hash = e.body_hash\n"
    "WHERE e.run_id = $1::uuid\n"
    "  AND e.address = $2::text\n"
    "  AND e.key_hash IN (\n"
    "    SELECT 'sha256:' || encode(sha256(convert_to($2::text || chr(10) || k.key, 'UTF8')), 'hex')\n"
    "    FROM unnest($3::text[]) AS k(key))\n"
    "  AND e.key = ANY ($3::text[])\n"
    "ORDER BY e.seq"
)


async def entries_by_key(
    pool: LoginPool,
    scope: Scope,
    run_id: UUID | None,
    session_address: str | None,
    keys: list[str] | None,
) -> list[row_types.EntriesByKeyRow]:
    """reads/entries_by_key.sql."""
    rows = await run_read(pool, scope, ENTRIES_BY_KEY, (run_id, session_address, keys))
    return [row_types.EntriesByKeyRow(**row) for row in rows]


LAST_APPROVED_CONFIGURATION = (
    "-- 04-launch, section 8, Read `last_approved_configuration.sql`: the configuration a person last approved for a workflow, which `changed` is computed against.\n"
    "-- parameters: p_workflow_id uuid, p_person uuid\n"
    "SELECT c.run_id,\n"
    "       c.document_hash,\n"
    "       c.hash\n"
    "FROM mission_control.effective_run_configuration c\n"
    "JOIN mission_control.approval a ON a.run_id = c.run_id AND a.kind = 'one_start' AND a.workflow_id = c.workflow_id\n"
    "WHERE c.workflow_id = $1::uuid\n"
    "  AND a.answered_by = $2::uuid\n"
    "  AND a.state IN ('approved', 'used')\n"
    "ORDER BY a.answered_at DESC\n"
    "LIMIT 1"
)


async def last_approved_configuration(
    pool: LoginPool, scope: Scope, p_workflow_id: UUID | None, p_person: UUID | None
) -> list[row_types.LastApprovedConfigurationRow]:
    """reads/last_approved_configuration.sql."""
    rows = await run_read(pool, scope, LAST_APPROVED_CONFIGURATION, (p_workflow_id, p_person))
    return [row_types.LastApprovedConfigurationRow(**row) for row in rows]


LAUNCH_VIEW = (
    "-- 04-launch, section 8, Read `launch_view.sql`: a run's launch: its status and sealed hashes, its one-start approval and its launch decision, at most one row.\n"
    "-- parameters: p_run_id uuid\n"
    "SELECT r.id AS run_id,\n"
    "       r.workflow_id,\n"
    "       r.status AS run_status,\n"
    "       r.result AS run_result,\n"
    "       r.configuration_hash,\n"
    "       c.stable_hash,\n"
    "       c.per_run_hash,\n"
    "       c.document_hash,\n"
    "       c.plan_hash,\n"
    "       c.renderer_version,\n"
    "       a.id AS approval_id,\n"
    "       mission_control.approval_effective_state(a.kind, a.state, a.lapses_at, now()) AS approval_state,\n"
    "       a.state AS approval_stored_state,\n"
    "       a.configuration_hash AS approval_hash,\n"
    "       a.short_code,\n"
    "       a.opened_at,\n"
    "       a.lapses_at,\n"
    "       a.answer,\n"
    "       a.answered_by,\n"
    "       a.answered_at,\n"
    "       a.used_at,\n"
    "       a.revoked_by,\n"
    "       a.revoked_at,\n"
    "       d.id AS decision_id,\n"
    "       d.kind AS decision_kind,\n"
    "       d.sponsor_id\n"
    "FROM mission_control.run r\n"
    "LEFT JOIN mission_control.effective_run_configuration c ON c.run_id = r.id\n"
    "LEFT JOIN mission_control.approval a ON a.run_id = r.id AND a.kind = 'one_start'\n"
    "LEFT JOIN mission_control.launch_decision d ON d.run_id = r.id\n"
    "WHERE r.id = $1::uuid"
)


async def launch_view(
    pool: LoginPool, scope: Scope, p_run_id: UUID | None
) -> list[row_types.LaunchViewRow]:
    """reads/launch_view.sql."""
    rows = await run_read(pool, scope, LAUNCH_VIEW, (p_run_id,))
    return [row_types.LaunchViewRow(**row) for row in rows]


LIST_CATALOG_ITEMS = (
    "-- 08-agent-configuration, section 8, Read `list_catalog_items.sql`: bounded keyset page.\n"
    "-- parameters: p_tenant_id uuid, p_kind text, p_state text, p_after_kind text, p_after_item text, p_after_version_key text, p_limit integer, p_principal_id uuid\n"
    "SELECT kind, item, version, version_key, ref, hash, state, admitted, runnable, publisher_id, created_at,\n"
    "       (ref = mission_control.resolve_latest_of(tenant_id, kind, item)) AS newest\n"
    "FROM mission_control.catalog_item\n"
    "WHERE tenant_id = $1::uuid\n"
    "  AND mission_control.catalog_item_granted(tenant_id, $8::uuid, kind, item)\n"
    "  AND ($2::text IS NULL OR kind = $2::text)\n"
    "  AND ($3::text IS NULL OR state = $3::text)\n"
    '  AND ($4::text IS NULL OR (kind COLLATE "C", item COLLATE "C") > ($4::text, $5::text)\n'
    '       OR (kind = $4::text AND item = $5::text AND version_key COLLATE "C" < $6::text COLLATE "C"))\n'
    'ORDER BY kind COLLATE "C", item COLLATE "C", version_key COLLATE "C" DESC\n'
    "LIMIT $7::integer"
)


async def list_catalog_items(
    pool: LoginPool,
    scope: Scope,
    p_tenant_id: UUID | None,
    p_kind: str | None,
    p_state: str | None,
    p_after_kind: str | None,
    p_after_item: str | None,
    p_after_version_key: str | None,
    p_limit: int | None,
    p_principal_id: UUID | None,
) -> list[row_types.ListCatalogItemsRow]:
    """reads/list_catalog_items.sql."""
    rows = await run_read(
        pool,
        scope,
        LIST_CATALOG_ITEMS,
        (
            p_tenant_id,
            p_kind,
            p_state,
            p_after_kind,
            p_after_item,
            p_after_version_key,
            p_limit,
            p_principal_id,
        ),
    )
    return [row_types.ListCatalogItemsRow(**row) for row in rows]


LIST_SECRETS = (
    "-- 10-sandbox-and-environment, section 8, Read `list_secrets.sql`: a page of the tenant's secrets by name, never `sealed`.\n"
    "-- parameters: tenant_id uuid, after text, row_limit integer\n"
    "SELECT name, state, hosts, changed_at\n"
    "FROM mission_control.secret\n"
    'WHERE tenant_id = $1::uuid AND name COLLATE "C" > $2::text COLLATE "C"\n'
    'ORDER BY name COLLATE "C"\n'
    "LIMIT $3::integer"
)


async def list_secrets(
    pool: LoginPool, scope: Scope, tenant_id: UUID | None, after: str | None, row_limit: int | None
) -> list[row_types.ListSecretsRow]:
    """reads/list_secrets.sql."""
    rows = await run_read(pool, scope, LIST_SECRETS, (tenant_id, after, row_limit))
    return [row_types.ListSecretsRow(**row) for row in rows]


LOCK_BY_HASH = (
    "-- 03-manifest-and-compiler, section 8, Read `lock_by_hash.sql`: one lock by its tenant and hash.\n"
    "-- parameters: tenant_id uuid, hash text\n"
    "SELECT tenant_id, hash, entries, written_by, subject_id, created_at\n"
    "FROM mission_control.lock\n"
    "WHERE tenant_id = $1::uuid AND hash = $2::text"
)


async def lock_by_hash(
    pool: LoginPool, scope: Scope, tenant_id: UUID | None, hash_: str | None
) -> list[row_types.LockByHashRow]:
    """reads/lock_by_hash.sql."""
    rows = await run_read(pool, scope, LOCK_BY_HASH, (tenant_id, hash_))
    return [row_types.LockByHashRow(**row) for row in rows]


ORPHAN_SANDBOXES = (
    "-- 10-sandbox-and-environment, section 8, Read `orphan_sandboxes.sql`: the sandboxes the sweep releases (R-10-12).\n"
    "-- parameters: tenant_id uuid, row_limit integer\n"
    "SELECT s.id, s.provider\n"
    "FROM mission_control.sandbox AS s\n"
    "JOIN mission_control.unit_attempt AS a\n"
    "  ON a.tenant_id = s.tenant_id AND a.run_id = s.run_id\n"
    " AND a.address = s.unit_address AND a.attempt = s.attempt\n"
    "WHERE s.tenant_id = $1::uuid\n"
    "  AND s.state NOT IN ('released', 'failed')\n"
    "  AND a.settled_at IS NOT NULL\n"
    "  AND a.settled_at < now() - interval '10 minutes'\n"
    'ORDER BY s.created_at, s.id COLLATE "C"\n'
    "LIMIT $2::integer"
)


async def orphan_sandboxes(
    pool: LoginPool, scope: Scope, tenant_id: UUID | None, row_limit: int | None
) -> list[row_types.OrphanSandboxesRow]:
    """reads/orphan_sandboxes.sql."""
    rows = await run_read(pool, scope, ORPHAN_SANDBOXES, (tenant_id, row_limit))
    return [row_types.OrphanSandboxesRow(**row) for row in rows]


OUTPUT_REVISION_AT = (
    "-- 13-transfer-and-outputs, section 8: the chosen revision's immutable source and first accepting decision.\n"
    "-- parameters: run_id uuid, address text, attempt integer, revision_id uuid\n"
    "SELECT r.revision_id,r.output,r.revision,r.hash,r.size,r.media_type,r.contract_hash,r.checks,\n"
    "       e.position AS submission_position,min(j.position)::bigint AS acceptance_position\n"
    "  FROM mission_control.output_revision r\n"
    "  JOIN mission_control.entry e ON e.id=r.revision_id\n"
    "  LEFT JOIN mission_control.accepted_head_history h ON h.revision_id=r.revision_id\n"
    "  LEFT JOIN mission_control.run_journal j ON j.run_id=h.run_id AND j.tx=h.decision_tx AND (j.kind='decision' OR j.event_type='output.edited')\n"
    " WHERE (r.run_id=$1::uuid OR EXISTS(SELECT 1 FROM mission_control.accepted_head_history link WHERE link.run_id=$1::uuid AND link.revision_id=r.revision_id AND link.address=r.address)) AND r.address=$2::text AND r.attempt=$3::integer AND r.revision_id=$4::uuid\n"
    " GROUP BY r.revision_id,e.position"
)


async def output_revision_at(
    pool: LoginPool,
    scope: Scope,
    run_id: UUID | None,
    address: str | None,
    attempt: int | None,
    revision_id: UUID | None,
) -> list[row_types.OutputRevisionAtRow]:
    """reads/output_revision_at.sql."""
    rows = await run_read(pool, scope, OUTPUT_REVISION_AT, (run_id, address, attempt, revision_id))
    return [row_types.OutputRevisionAtRow(**row) for row in rows]


PROVIDER_CHECKPOINT_GET = (
    "-- 06-provider-port-and-deep-agents-adapter, section 8, Read `provider_checkpoint_get.sql`: one checkpoint or none, every column of the row; a null checkpoint id gives the newest.\n"
    "-- parameters: thread_id text, checkpoint_ns text, checkpoint_id text\n"
    "-- reading: 06 gives no tenant parameter; the tenant is the transaction's, by 01's policy tenant_isolation\n"
    "SELECT tenant_id, thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id, run_id, unit_address, attempt,\n"
    "       session, body, body_hash, body_type, metadata, created_at\n"
    "FROM mission_control.provider_checkpoint\n"
    "WHERE thread_id = $1::text AND checkpoint_ns = $2::text AND ($3::text IS NULL OR checkpoint_id = $3::text)\n"
    "ORDER BY checkpoint_id DESC\n"
    "LIMIT 1"
)


async def provider_checkpoint_get(
    pool: LoginPool,
    scope: Scope,
    thread_id: str | None,
    checkpoint_ns: str | None,
    checkpoint_id: str | None,
) -> list[row_types.ProviderCheckpointGetRow]:
    """reads/provider_checkpoint_get.sql."""
    rows = await run_read(
        pool, scope, PROVIDER_CHECKPOINT_GET, (thread_id, checkpoint_ns, checkpoint_id)
    )
    return [row_types.ProviderCheckpointGetRow(**row) for row in rows]


PROVIDER_CHECKPOINT_LIST = (
    "-- 06-provider-port-and-deep-agents-adapter, section 8, Read `provider_checkpoint_list.sql`: a session's checkpoints, whole rows with the body, newest first: the saver's alist.\n"
    "-- parameters: thread_id text, checkpoint_ns text, before text, filter jsonb, limit integer\n"
    "-- reading: 06 gives no tenant parameter; the tenant is the transaction's, by 01's policy tenant_isolation;\n"
    '-- "newest first" is checkpoint_id descending, the library\'s id that sorts by time\n'
    "SELECT tenant_id, thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id, run_id, unit_address, attempt,\n"
    "       session, body, body_hash, body_type, metadata, created_at\n"
    "FROM mission_control.provider_checkpoint\n"
    "WHERE thread_id = $1::text\n"
    "  AND ($2::text IS NULL OR checkpoint_ns = $2::text)\n"
    "  AND ($3::text IS NULL OR checkpoint_id < $3::text)\n"
    "  AND ($4::jsonb IS NULL OR metadata @> $4::jsonb)\n"
    "ORDER BY checkpoint_id DESC\n"
    "LIMIT $5::integer"
)


async def provider_checkpoint_list(
    pool: LoginPool,
    scope: Scope,
    thread_id: str | None,
    checkpoint_ns: str | None,
    before: str | None,
    filter_: JsonValue | None,
    limit: int | None,
) -> list[row_types.ProviderCheckpointListRow]:
    """reads/provider_checkpoint_list.sql."""
    rows = await run_read(
        pool, scope, PROVIDER_CHECKPOINT_LIST, (thread_id, checkpoint_ns, before, filter_, limit)
    )
    return [row_types.ProviderCheckpointListRow(**row) for row in rows]


PROVIDER_CHECKPOINT_WRITES = (
    "-- 06-provider-port-and-deep-agents-adapter, section 8, Read `provider_checkpoint_writes.sql`: every column of the writes that follow one checkpoint, in the library's writes_sort_key order.\n"
    "-- parameters: thread_id text, checkpoint_ns text, checkpoint_id text\n"
    "-- reading: 06 gives no tenant parameter; the tenant is the transaction's, by 01's policy tenant_isolation\n"
    "-- reading: writes_sort_key compares Python strings, so task_path and task_id are ordered in codepoint order,\n"
    '-- COLLATE "C", whatever the database\'s default collation\n'
    "SELECT tenant_id, thread_id, checkpoint_ns, checkpoint_id, task_id, task_path, idx, channel, value, value_hash,\n"
    "       value_type\n"
    "FROM mission_control.provider_checkpoint_write\n"
    "WHERE thread_id = $1::text AND checkpoint_ns = $2::text AND checkpoint_id = $3::text\n"
    'ORDER BY task_path COLLATE "C", task_id COLLATE "C", idx'
)


async def provider_checkpoint_writes(
    pool: LoginPool,
    scope: Scope,
    thread_id: str | None,
    checkpoint_ns: str | None,
    checkpoint_id: str | None,
) -> list[row_types.ProviderCheckpointWritesRow]:
    """reads/provider_checkpoint_writes.sql."""
    rows = await run_read(
        pool, scope, PROVIDER_CHECKPOINT_WRITES, (thread_id, checkpoint_ns, checkpoint_id)
    )
    return [row_types.ProviderCheckpointWritesRow(**row) for row in rows]


READ_TASK_ROUND = (
    "-- 14 \u00a78. Resolve the immutable packet under the presenting reviewer's current rights.\n"
    "-- parameters: run_id uuid, address text, round integer, actor uuid\n"
    "SELECT display->'packet' AS packet,display->>'packet_hash' AS packet_hash\n"
    "FROM (SELECT mission_control.review_packet_for($1::uuid,$2::text,$3::integer,$4::uuid) display) d\n"
    "WHERE display IS NOT NULL"
)


async def read_task_round(
    pool: LoginPool,
    scope: Scope,
    run_id: UUID | None,
    address: str | None,
    round_: int | None,
    actor: UUID | None,
) -> list[row_types.ReadTaskRoundRow]:
    """reads/read_task_round.sql."""
    rows = await run_read(pool, scope, READ_TASK_ROUND, (run_id, address, round_, actor))
    return [row_types.ReadTaskRoundRow(**row) for row in rows]


RUN_JOURNAL_ROWS = (
    "-- 05-engine, section 8, Read `run_journal_rows.sql`: every row of the run's journal in position order. Read by the test of A8.\n"
    "-- parameters: run_id uuid\n"
    "SELECT position, kind, scope, body\n"
    "  FROM mission_control.run_journal\n"
    " WHERE run_id = $1::uuid\n"
    " ORDER BY position"
)


async def run_journal_rows(
    pool: LoginPool, scope: Scope, run_id: UUID | None
) -> list[row_types.RunJournalRowsRow]:
    """reads/run_journal_rows.sql."""
    rows = await run_read(pool, scope, RUN_JOURNAL_ROWS, (run_id,))
    return [row_types.RunJournalRowsRow(**row) for row in rows]


RUN_OVERVIEW = (
    "-- 05-engine, section 8, Read `run_overview.sql`: one row, or none: the run, its units by status, its open units by wait reason and its ticks. The reply of `show_run`.\n"
    "-- parameters: run_id uuid\n"
    "-- reading: `waiting` counts the open units that are not running whose wait reason, with `awaiting_decision`\n"
    "-- derived (a `ready` unit with no stored wait reason, 7.11), is not null; a `running` unit never counts.\n"
    "SELECT r.id AS run_id,\n"
    "       r.workflow_id,\n"
    "       r.status,\n"
    "       r.result,\n"
    "       r.accepted,\n"
    "       r.created_at,\n"
    "       r.started_at,\n"
    "       r.ended_at,\n"
    "       r.position,\n"
    "       (SELECT jsonb_object_agg(s.status, (SELECT count(*) FROM mission_control.unit u\n"
    "                                            WHERE u.run_id = r.id AND u.status = s.status))\n"
    "          FROM unnest(ARRAY['blocked', 'ready', 'running', 'paused', 'waiting', 'accepted', 'rejected', 'failed',\n"
    "                            'cancelled', 'skipped', 'invalidated']) AS s(status)) AS units,\n"
    "       (SELECT COALESCE(jsonb_object_agg(w.wait_reason, w.n), '{}'::jsonb)\n"
    "          FROM (SELECT d.wait_reason, count(*) AS n\n"
    "                  FROM (SELECT CASE\n"
    "                                 WHEN u.status = 'ready' AND u.wait_reason IS NULL THEN 'awaiting_decision'\n"
    "                                 ELSE u.wait_reason\n"
    "                               END AS wait_reason\n"
    "                          FROM mission_control.unit u\n"
    "                         WHERE u.run_id = r.id\n"
    "                           AND u.status <> 'running'\n"
    "                           AND NOT (u.status IN ('accepted', 'skipped', 'cancelled', 'invalidated')\n"
    "                                    OR (u.status IN ('rejected', 'failed') AND NOT u.held))) AS d\n"
    "                 WHERE d.wait_reason IS NOT NULL\n"
    "                 GROUP BY d.wait_reason) AS w) AS waiting,\n"
    "       (SELECT max(t.started_at) FROM mission_control.tick_record t WHERE t.run_id = r.id) AS last_tick_at,\n"
    "       (SELECT count(*) FROM mission_control.tick_record t WHERE t.run_id = r.id) AS ticks\n"
    "  FROM mission_control.run r\n"
    " WHERE r.id = $1::uuid"
)


async def run_overview(
    pool: LoginPool, scope: Scope, run_id: UUID | None
) -> list[row_types.RunOverviewRow]:
    """reads/run_overview.sql."""
    rows = await run_read(pool, scope, RUN_OVERVIEW, (run_id,))
    return [row_types.RunOverviewRow(**row) for row in rows]


RUN_PROJECTION = (
    "-- 05-engine, section 8, Read `run_projection.sql`: one row: the run's units (the twelve columns of `UnitProjection`), edge outcomes, facts, accepted heads, result and accepted. Read by the test of A8.\n"
    "-- parameters: run_id uuid\n"
    "-- reading: one row always; with no run row, every list is empty and result and accepted are null.\n"
    "-- reading: addresses are ordered in codepoint order, COLLATE \"C\" (05's address order, as Python's sorted())\n"
    "SELECT (SELECT COALESCE(jsonb_agg(jsonb_build_object(\n"
    "                 'address', u.address, 'stage', u.stage, 'kind', u.kind, 'parent', u.parent,\n"
    "                 'status', u.status, 'held', u.held, 'attempt', u.attempt, 'wait_reason', u.wait_reason,\n"
    "                 'wait_detail', u.wait_detail, 'release_result', u.release_result, 'reason', u.reason,\n"
    "                 'reason_detail', u.reason_detail) ORDER BY u.address COLLATE \"C\"), '[]'::jsonb)\n"
    "          FROM mission_control.unit u WHERE u.run_id = $1::uuid) AS units,\n"
    "       (SELECT COALESCE(jsonb_agg(jsonb_build_object(\n"
    "                 'upstream', e.upstream, 'consumer', e.consumer, 'form', e.form, 'outcome', e.outcome)\n"
    '                 ORDER BY e.upstream COLLATE "C", e.consumer COLLATE "C", e.form), \'[]\'::jsonb)\n'
    "          FROM mission_control.edge_outcome e WHERE e.run_id = $1::uuid) AS edge_outcomes,\n"
    "       (SELECT COALESCE(jsonb_agg(jsonb_build_object('address', f.address, 'name', f.name, 'value', f.value)\n"
    "                 ORDER BY f.address COLLATE \"C\", f.name), '[]'::jsonb)\n"
    "          FROM mission_control.fact f WHERE f.run_id = $1::uuid) AS facts,\n"
    "       (SELECT COALESCE(jsonb_agg(jsonb_build_object('address', h.address, 'output', h.output, 'hash', h.hash)\n"
    "                 ORDER BY h.address COLLATE \"C\", h.output), '[]'::jsonb)\n"
    "          FROM mission_control.accepted_head h WHERE h.run_id = $1::uuid) AS accepted_heads,\n"
    "       r.result,\n"
    "       r.accepted\n"
    "  FROM (SELECT 1) AS one\n"
    "  LEFT JOIN mission_control.run r ON r.id = $1::uuid"
)


async def run_projection(
    pool: LoginPool, scope: Scope, run_id: UUID | None
) -> list[row_types.RunProjectionRow]:
    """reads/run_projection.sql."""
    rows = await run_read(pool, scope, RUN_PROJECTION, (run_id,))
    return [row_types.RunProjectionRow(**row) for row in rows]


RUN_SEALED_VALUES = (
    "-- 05-engine, section 8, Read `run_sealed_values.sql`: one row, or none: the sealed engine values, the graph's hash, the graph's canonical text and the inputs of 04's `effective_run_configuration` row of the run.\n"
    "-- parameters: run_id uuid\n"
    "SELECT scheduler, scope_width, silence_bound_s, reconcile_interval_s, admission_batch, fairness,\n"
    "       graph_hash, graph, inputs\n"
    "  FROM mission_control.effective_run_configuration\n"
    " WHERE run_id = $1::uuid"
)


async def run_sealed_values(
    pool: LoginPool, scope: Scope, run_id: UUID | None
) -> list[row_types.RunSealedValuesRow]:
    """reads/run_sealed_values.sql."""
    rows = await run_read(pool, scope, RUN_SEALED_VALUES, (run_id,))
    return [row_types.RunSealedValuesRow(**row) for row in rows]


RUN_SESSIONS = (
    "-- 07-record, section 8, Read `run_sessions.sql`: the distinct `address text` of the run's entries, in address order.\n"
    "-- parameters: run_id uuid\n"
    '-- reading: address order is codepoint order, COLLATE "C" (05\'s address order); GROUP BY gives the distinct\n'
    "-- addresses, since SELECT DISTINCT cannot order by a collated expression it does not select\n"
    "SELECT e.address\n"
    "FROM mission_control.entry AS e\n"
    "WHERE e.run_id = $1::uuid AND e.kind <> 'reasoning' AND e.data_class IS NULL AND e.terms IS NULL\n"
    "GROUP BY e.address\n"
    'ORDER BY e.address COLLATE "C"'
)


async def run_sessions(
    pool: LoginPool, scope: Scope, run_id: UUID | None
) -> list[row_types.RunSessionsRow]:
    """reads/run_sessions.sql."""
    rows = await run_read(pool, scope, RUN_SESSIONS, (run_id,))
    return [row_types.RunSessionsRow(**row) for row in rows]


RUN_UNITS = (
    "-- 05-engine, section 8, Read `run_units.sql`: at most `$4` rows in address order, after `$3`: the columns of `UnitLine`, the attempt's from the unit's current attempt. The reply of `list_units`.\n"
    "-- parameters: run_id uuid, status text, after text, limit integer\n"
    '-- reading: "address order" is codepoint order, COLLATE "C" (Python\'s sorted() of the same strings), for the order\n'
    "-- and for the page's bound alike, whatever the database's default collation\n"
    "SELECT u.address,\n"
    "       u.kind,\n"
    "       u.status,\n"
    "       u.held,\n"
    "       u.attempt,\n"
    "       CASE\n"
    "         WHEN u.status = 'running' AND a.settled_at IS NOT NULL AND a.decided_at IS NULL THEN 'awaiting_decision'\n"
    "         WHEN u.status = 'ready' AND u.wait_reason IS NULL THEN 'awaiting_decision'\n"
    "         ELSE u.wait_reason\n"
    "       END AS wait_reason,\n"
    "       u.wait_detail,\n"
    "       u.release_result,\n"
    "       u.reason,\n"
    "       u.reason_detail,\n"
    "       a.settlement,\n"
    "       u.ready_at,\n"
    "       a.admitted_at,\n"
    "       a.start_requested_at,\n"
    "       a.session_started_at,\n"
    "       a.first_model_call_at,\n"
    "       a.settled_at,\n"
    "       a.decided_at,\n"
    "       u.stage AS definition_address,\n"
    "       u.parent AS parent_address,\n"
    "       u.scope AS owner_scope,\n"
    "       u.product_hash\n"
    "  FROM mission_control.unit u\n"
    "  LEFT JOIN mission_control.unit_attempt a\n"
    "         ON a.run_id = u.run_id AND a.address = u.address AND a.attempt = u.attempt\n"
    " WHERE u.run_id = $1::uuid\n"
    "   AND ($2::text IS NULL OR u.status = $2::text)\n"
    '   AND ($3::text IS NULL OR u.address COLLATE "C" > $3::text COLLATE "C")\n'
    ' ORDER BY u.address COLLATE "C"\n'
    " LIMIT $4::integer"
)


async def run_units(
    pool: LoginPool,
    scope: Scope,
    run_id: UUID | None,
    status: str | None,
    after: str | None,
    limit: int | None,
) -> list[row_types.RunUnitsRow]:
    """reads/run_units.sql."""
    rows = await run_read(pool, scope, RUN_UNITS, (run_id, status, after, limit))
    return [row_types.RunUnitsRow(**row) for row in rows]


SESSION_ENTRIES = (
    "-- 07-record, section 8, Read `session_entries.sql`: at most $4 rows of the session log $2, in `seq` order, after $3.\n"
    "-- parameters: run_id uuid, session_address text, after_seq integer, limit integer\n"
    "SELECT e.run_id, e.unit_address, e.attempt, e.session, e.sub, e.address, e.seq, e.key, e.position, e.kind,\n"
    "       e.kind_version, e.state, e.time, e.actor, e.facts, e.body_hash, e.body_size, e.body_media_type,\n"
    "       e.body_inline, e.excerpt, e.not_kept, e.uses, e.after_point, e.cause, e.trust, e.data_class, e.level,\n"
    "       e.level_note, e.terms, e.filled_in, e.reopened, e.abandoned_reason, e.recorded_at,\n"
    "       (CASE WHEN e.body_hash IS NULL THEN NULL\n"
    "             WHEN e.not_kept THEN 'not_kept'\n"
    "             WHEN e.body_inline IS NOT NULL THEN 'present'\n"
    "             ELSE coalesce(b.state, 'lost') END)::text AS body_state\n"
    "FROM mission_control.entry AS e\n"
    "LEFT JOIN mission_control.blob AS b ON b.tenant_id = e.tenant_id AND b.hash = e.body_hash\n"
    "WHERE e.run_id = $1::uuid\n"
    "  AND e.address = $2::text\n"
    "  AND ($3::integer IS NULL OR e.seq > $3::integer)\n"
    "ORDER BY e.seq\n"
    "LIMIT $4::integer"
)


async def session_entries(
    pool: LoginPool,
    scope: Scope,
    run_id: UUID | None,
    session_address: str | None,
    after_seq: int | None,
    limit: int | None,
) -> list[row_types.SessionEntriesRow]:
    """reads/session_entries.sql."""
    rows = await run_read(pool, scope, SESSION_ENTRIES, (run_id, session_address, after_seq, limit))
    return [row_types.SessionEntriesRow(**row) for row in rows]


SESSION_NEWEST_FAULT = (
    "-- 07-record, section 8, Read `session_newest_fault.sql`: one row or none: the `fault` entry of the session log with the largest `seq` whose fact `kind` is in $3.\n"
    "-- parameters: run_id uuid, session_address text, fault_kinds text[]\n"
    "SELECT e.run_id, e.unit_address, e.attempt, e.session, e.sub, e.address, e.seq, e.key, e.position, e.kind,\n"
    "       e.kind_version, e.state, e.time, e.actor, e.facts, e.body_hash, e.body_size, e.body_media_type,\n"
    "       e.body_inline, e.excerpt, e.not_kept, e.uses, e.after_point, e.cause, e.trust, e.data_class, e.level,\n"
    "       e.level_note, e.terms, e.filled_in, e.reopened, e.abandoned_reason, e.recorded_at,\n"
    "       (CASE WHEN e.body_hash IS NULL THEN NULL\n"
    "             WHEN e.not_kept THEN 'not_kept'\n"
    "             WHEN e.body_inline IS NOT NULL THEN 'present'\n"
    "             ELSE coalesce(b.state, 'lost') END)::text AS body_state\n"
    "FROM mission_control.entry AS e\n"
    "LEFT JOIN mission_control.blob AS b ON b.tenant_id = e.tenant_id AND b.hash = e.body_hash\n"
    "WHERE e.run_id = $1::uuid\n"
    "  AND e.address = $2::text\n"
    "  AND e.kind = 'fault'\n"
    "  AND (e.facts ->> 'kind') = ANY ($3::text[])\n"
    "ORDER BY e.seq DESC\n"
    "LIMIT 1"
)


async def session_newest_fault(
    pool: LoginPool,
    scope: Scope,
    run_id: UUID | None,
    session_address: str | None,
    fault_kinds: list[str] | None,
) -> list[row_types.SessionNewestFaultRow]:
    """reads/session_newest_fault.sql."""
    rows = await run_read(pool, scope, SESSION_NEWEST_FAULT, (run_id, session_address, fault_kinds))
    return [row_types.SessionNewestFaultRow(**row) for row in rows]


SHOW_HOST_CEILING = (
    "-- 10-sandbox-and-environment, section 8, Read `show_host_ceiling.sql`: the tenant's host ceiling; no row reads as `*`.\n"
    "-- parameters: tenant_id uuid\n"
    "SELECT hosts, changed_at FROM mission_control.host_ceiling WHERE tenant_id = $1::uuid"
)


async def show_host_ceiling(
    pool: LoginPool, scope: Scope, tenant_id: UUID | None
) -> list[row_types.ShowHostCeilingRow]:
    """reads/show_host_ceiling.sql."""
    rows = await run_read(pool, scope, SHOW_HOST_CEILING, (tenant_id,))
    return [row_types.ShowHostCeilingRow(**row) for row in rows]


TICK_REPLY = (
    "-- 05-engine, section 8, Read `tick_reply.sql`: the object `apply_decisions` returned for that tick, or no row.\n"
    "-- parameters: tick_id uuid\n"
    "SELECT work\n"
    "  FROM mission_control.tick_record\n"
    " WHERE tick_id = $1::uuid"
)


async def tick_reply(
    pool: LoginPool, scope: Scope, tick_id: UUID | None
) -> list[row_types.TickReplyRow]:
    """reads/tick_reply.sql."""
    rows = await run_read(pool, scope, TICK_REPLY, (tick_id,))
    return [row_types.TickReplyRow(**row) for row in rows]


UNIT_ENTRIES = (
    "-- 07-record, section 8, Read `unit_entries.sql`: at most $4 rows of the run whose `address` is $2 or starts with $2 || '/', with `position` above $3, in position order.\n"
    "-- parameters: run_id uuid, address_prefix text, after_position bigint, limit integer\n"
    "SELECT e.run_id, e.unit_address, e.attempt, e.session, e.sub, e.address, e.seq, e.key, e.position, e.kind,\n"
    "       e.kind_version, e.state, e.time, e.actor, e.facts, e.body_hash, e.body_size, e.body_media_type,\n"
    "       e.body_inline, e.excerpt, e.not_kept, e.uses, e.after_point, e.cause, e.trust, e.data_class, e.level,\n"
    "       e.level_note, e.terms, e.filled_in, e.reopened, e.abandoned_reason, e.recorded_at,\n"
    "       (CASE WHEN e.body_hash IS NULL THEN NULL\n"
    "             WHEN e.not_kept THEN 'not_kept'\n"
    "             WHEN e.body_inline IS NOT NULL THEN 'present'\n"
    "             ELSE coalesce(b.state, 'lost') END)::text AS body_state\n"
    "FROM mission_control.entry AS e\n"
    "LEFT JOIN mission_control.blob AS b ON b.tenant_id = e.tenant_id AND b.hash = e.body_hash\n"
    "WHERE e.run_id = $1::uuid AND e.kind <> 'reasoning' AND e.data_class IS NULL AND e.terms IS NULL\n"
    "  AND ($2::text = '' OR e.address = $2::text OR starts_with(e.address, $2::text || '/'))\n"
    "  AND ($3::bigint IS NULL OR e.position > $3::bigint)\n"
    "ORDER BY e.position\n"
    "LIMIT $4::integer"
)


async def unit_entries(
    pool: LoginPool,
    scope: Scope,
    run_id: UUID | None,
    address_prefix: str | None,
    after_position: int | None,
    limit: int | None,
) -> list[row_types.UnitEntriesRow]:
    """reads/unit_entries.sql."""
    rows = await run_read(
        pool, scope, UNIT_ENTRIES, (run_id, address_prefix, after_position, limit)
    )
    return [row_types.UnitEntriesRow(**row) for row in rows]


UNIT_GATE = (
    "-- 05-engine, section 8, Read `unit_gate.sql`: one row, or none when the unit or the attempt does not exist: the run's status, the unit's status, whether the attempt is current and whether it settled.\n"
    "-- parameters: run_id uuid, address text, attempt integer\n"
    "SELECT CASE WHEN EXISTS(SELECT 1 FROM mission_control.budget_waiter w WHERE w.run_id=r.id AND w.address=u.address\n"
    "       AND w.attempt=a.attempt AND (w.state='expired' OR (w.state='parked' AND w.expires_at<=statement_timestamp()))) THEN 'ended'\n"
    "       WHEN EXISTS(SELECT 1 FROM mission_control.run_prefix_stop f WHERE f.run_id=r.id AND (u.address=f.prefix OR starts_with(u.address,f.prefix||'/'))) THEN 'ended'\n"
    "       WHEN r.status='active' AND (EXISTS(SELECT 1 FROM mission_control.budget_waiter w WHERE w.run_id=r.id AND w.address=u.address\n"
    "                AND w.attempt=a.attempt AND w.state='parked') OR EXISTS(SELECT 1 FROM mission_control.run_money_account m WHERE m.run_id=r.id\n"
    "                AND m.maximum_usd <= (SELECT coalesce(sum(p.amount_usd),0) FROM mission_control.money_posting p WHERE p.run_id=r.id)) OR EXISTS(SELECT 1 FROM mission_control.run_control_fence f WHERE f.run_id=r.id AND f.cleared IS NULL\n"
    "              AND (f.prefix='' OR u.address=f.prefix OR starts_with(u.address,f.prefix||'/')))) THEN 'paused' ELSE r.status END AS run_status,\n"
    "       u.status AS unit_status,\n"
    "       (u.attempt = a.attempt) AS current,\n"
    "       (a.settled_at IS NOT NULL) AS settled,\n"
    "       EXISTS(SELECT 1 FROM mission_control.sandbox_handoff h WHERE h.run_id=r.id AND h.address=u.address\n"
    "              AND h.attempt=a.attempt AND h.generation=(a.sessions->-1->>'session')::integer\n"
    "              AND h.phase NOT IN ('agent_in_control','closed')) AS workspace_held,\n"
    "       EXISTS(SELECT 1 FROM mission_control.run_money_account m WHERE m.run_id=r.id AND m.maximum_usd<=\n"
    "        (SELECT coalesce(sum(p.amount_usd),0) FROM mission_control.money_posting p WHERE p.run_id=r.id)) AS budget_exhausted,\n"
    "       (SELECT w.display->'saved'->>'workspace_hash' FROM mission_control.budget_waiter w WHERE w.run_id=r.id\n"
    "          AND w.address=u.address AND w.attempt=a.attempt AND w.state='released' ORDER BY w.generation DESC LIMIT 1) AS budget_snapshot\n"
    "  FROM mission_control.unit u\n"
    "  JOIN mission_control.run r ON r.id = u.run_id\n"
    "  JOIN mission_control.unit_attempt a ON a.run_id = u.run_id AND a.address = u.address\n"
    " WHERE u.run_id = $1::uuid\n"
    "   AND u.address = $2::text\n"
    "   AND a.attempt = $3::integer"
)


async def unit_gate(
    pool: LoginPool, scope: Scope, run_id: UUID | None, address: str | None, attempt: int | None
) -> list[row_types.UnitGateRow]:
    """reads/unit_gate.sql."""
    rows = await run_read(pool, scope, UNIT_GATE, (run_id, address, attempt))
    return [row_types.UnitGateRow(**row) for row in rows]


UNIT_PLAN = (
    "-- 05-engine, section 8, Read `unit_plan.sql`: one row, or none: the attempt's sealed plan, its hash, its configuration hash and its repair turns.\n"
    "-- parameters: run_id uuid, address text, attempt integer\n"
    "SELECT plan, plan_hash, configuration_hash, repair_turns\n"
    "  FROM mission_control.unit_attempt\n"
    " WHERE run_id = $1::uuid\n"
    "   AND address = $2::text\n"
    "   AND attempt = $3::integer"
)


async def unit_plan(
    pool: LoginPool, scope: Scope, run_id: UUID | None, address: str | None, attempt: int | None
) -> list[row_types.UnitPlanRow]:
    """reads/unit_plan.sql."""
    rows = await run_read(pool, scope, UNIT_PLAN, (run_id, address, attempt))
    return [row_types.UnitPlanRow(**row) for row in rows]
