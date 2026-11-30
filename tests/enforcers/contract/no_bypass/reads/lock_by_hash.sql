-- 03-manifest-and-compiler, section 8, Read `lock_by_hash.sql`: one lock by its tenant and hash.
-- parameters: tenant_id uuid, hash text
SELECT tenant_id, hash, entries, written_by, subject_id, created_at
FROM mission_control.lock
WHERE tenant_id = $1::uuid AND hash = $2::text
