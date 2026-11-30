-- 06-provider-port-and-deep-agents-adapter, section 8, Read `provider_checkpoint_get.sql`: one checkpoint or none, every column of the row; a null checkpoint id gives the newest.
-- parameters: thread_id text, checkpoint_ns text, checkpoint_id text
-- reading: 06 gives no tenant parameter; the tenant is the transaction's, by 01's policy tenant_isolation
SELECT tenant_id, thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id, run_id, unit_address, attempt,
       session, body, body_hash, body_type, metadata, created_at
FROM mission_control.provider_checkpoint
WHERE thread_id = $1::text AND checkpoint_ns = $2::text AND ($3::text IS NULL OR checkpoint_id = $3::text)
ORDER BY checkpoint_id DESC
LIMIT 1
