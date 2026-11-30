-- 03-manifest-and-compiler, section 8, Read `check_result_by_manifest.sql`: the check results of one manifest's bytes, newest first.
-- parameters: tenant_id uuid, manifest_hash text, row_limit int
SELECT id, tenant_id, workflow_id, manifest_hash, result_hash, release, catalog_generation, provider_table_version,
       outcome, refusals, open_items, warnings, forecast_hash, lock_hash, subject_id, actor_chain, authority,
       recorded_at
FROM mission_control.check_result
WHERE tenant_id = $1::uuid AND manifest_hash = $2::text
ORDER BY recorded_at DESC, id
LIMIT $3::int
