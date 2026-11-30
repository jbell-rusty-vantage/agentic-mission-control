-- 06-provider-port-and-deep-agents-adapter, section 8, Read `provider_checkpoint_list.sql`: a session's checkpoints, whole rows with the body, newest first: the saver's alist.
-- parameters: thread_id text, checkpoint_ns text, before text, filter jsonb, limit integer
-- reading: 06 gives no tenant parameter; the tenant is the transaction's, by 01's policy tenant_isolation;
-- "newest first" is checkpoint_id descending, the library's id that sorts by time
SELECT tenant_id, thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id, run_id, unit_address, attempt,
       session, body, body_hash, body_type, metadata, created_at
FROM mission_control.provider_checkpoint
WHERE thread_id = $1::text
  AND ($2::text IS NULL OR checkpoint_ns = $2::text)
  AND ($3::text IS NULL OR checkpoint_id < $3::text)
  AND ($4::jsonb IS NULL OR metadata @> $4::jsonb)
ORDER BY checkpoint_id DESC
LIMIT $5::integer
