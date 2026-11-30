-- 04-launch, section 8, Read `approval_view.sql`: one approval of the tenant, its state effective at now, at most one row.
-- parameters: p_approval_id uuid
SELECT a.id AS approval_id,
       a.kind,
       mission_control.approval_effective_state(a.kind, a.state, a.lapses_at, now()) AS state,
       a.state AS stored_state,
       a.run_id,
       a.workflow_id,
       a.configuration_hash,
       a.plan_hash,
       a.renderer_version,
       a.short_code,
       a.opened_at,
       a.lapses_at,
       a.answered_by,
       a.answered_at,
       a.answer,
       a.used_at,
       a.revoked_by,
       a.revoked_at
FROM mission_control.approval a
WHERE a.id = $1::uuid
