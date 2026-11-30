-- 04-launch, section 8, Read `launch_view.sql`: a run's launch: its status and sealed hashes, its one-start approval and its launch decision, at most one row.
-- parameters: p_run_id uuid
SELECT r.id AS run_id,
       r.workflow_id,
       r.status AS run_status,
       r.result AS run_result,
       r.configuration_hash,
       c.stable_hash,
       c.per_run_hash,
       c.document_hash,
       c.plan_hash,
       c.renderer_version,
       a.id AS approval_id,
       mission_control.approval_effective_state(a.kind, a.state, a.lapses_at, now()) AS approval_state,
       a.state AS approval_stored_state,
       a.configuration_hash AS approval_hash,
       a.short_code,
       a.opened_at,
       a.lapses_at,
       a.answer,
       a.answered_by,
       a.answered_at,
       a.used_at,
       a.revoked_by,
       a.revoked_at,
       d.id AS decision_id,
       d.kind AS decision_kind,
       d.sponsor_id
FROM mission_control.run r
LEFT JOIN mission_control.effective_run_configuration c ON c.run_id = r.id
LEFT JOIN mission_control.approval a ON a.run_id = r.id AND a.kind = 'one_start'
LEFT JOIN mission_control.launch_decision d ON d.run_id = r.id
WHERE r.id = $1::uuid
