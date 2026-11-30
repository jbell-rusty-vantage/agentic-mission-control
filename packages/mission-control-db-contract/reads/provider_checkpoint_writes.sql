-- 06-provider-port-and-deep-agents-adapter, section 8, Read `provider_checkpoint_writes.sql`: every column of the writes that follow one checkpoint, in the library's writes_sort_key order.
-- parameters: thread_id text, checkpoint_ns text, checkpoint_id text
-- reading: 06 gives no tenant parameter; the tenant is the transaction's, by 01's policy tenant_isolation
SELECT tenant_id, thread_id, checkpoint_ns, checkpoint_id, task_id, task_path, idx, channel, value, value_hash,
       value_type
FROM mission_control.provider_checkpoint_write
WHERE thread_id = $1::text AND checkpoint_ns = $2::text AND checkpoint_id = $3::text
ORDER BY task_path, task_id, idx
