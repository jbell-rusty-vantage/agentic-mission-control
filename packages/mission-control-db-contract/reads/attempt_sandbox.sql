-- 10-sandbox-and-environment, section 8, Read `attempt_sandbox.sql`: the sandbox of one unit attempt, for `teardown` (R-10-12).
-- parameters: tenant_id uuid, run_id uuid, unit_address text, attempt integer
SELECT id, provider, state
FROM mission_control.sandbox
WHERE tenant_id = $1::uuid AND run_id = $2::uuid AND unit_address = $3::text AND attempt = $4::integer
