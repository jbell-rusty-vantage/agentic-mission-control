-- 04-launch, section 8, Read `last_approved_configuration.sql`: the configuration a person last approved for a workflow, which `changed` is computed against.
-- parameters: p_workflow_id uuid, p_person uuid
SELECT c.run_id,
       c.document_hash,
       c.hash
FROM mission_control.effective_run_configuration c
JOIN mission_control.approval a ON a.run_id = c.run_id AND a.kind = 'one_start' AND a.workflow_id = c.workflow_id
WHERE c.workflow_id = $1::uuid
  AND a.answered_by = $2::uuid
  AND a.state IN ('approved', 'used')
ORDER BY a.answered_at DESC
LIMIT 1
