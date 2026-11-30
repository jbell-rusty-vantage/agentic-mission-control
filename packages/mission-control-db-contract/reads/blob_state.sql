-- 07-record, section 8, Read `blob_state.sql`: one row or none, for the transaction's tenant: `state text`, `size bigint`, `media_type text`, `data_class text`, `outside boolean`.
-- parameters: hash text
SELECT b.state, b.size, b.media_type, b.data_class, b.outside
FROM mission_control.blob AS b
WHERE b.tenant_id = mission_control.current_tenant()
  AND b.hash = $1::text
