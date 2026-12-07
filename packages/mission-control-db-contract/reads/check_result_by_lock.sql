-- 03-manifest-and-compiler, section 8, Read `check_result_by_lock.sql`: the passing check result that the operation `submit` names by its lock's hash, for one workflow.
-- parameters: tenant_id uuid, lock_hash text, workflow_id uuid, manifest_hash text, caller_id uuid
SELECT id, tenant_id, workflow_id, manifest_hash, result_hash, release, catalog_generation, provider_table_version,
       outcome, refusals, open_items, warnings, forecast_hash, lock_hash, subject_id, actor_chain, authority,
       recorded_at
FROM mission_control.check_result
WHERE tenant_id = $1::uuid AND lock_hash = $2::text AND workflow_id = $3::uuid AND outcome = 'passed'
  AND ($5::uuid IS NULL OR (actor_chain->-1->>'principal')::uuid = $5::uuid)
ORDER BY (manifest_hash = $4::text) DESC, recorded_at DESC, id
LIMIT 1
