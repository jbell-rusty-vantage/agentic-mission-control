-- 10-sandbox-and-environment, section 8, Read `show_host_ceiling.sql`: the tenant's host ceiling; no row reads as `*`.
-- parameters: tenant_id uuid
SELECT hosts, changed_at FROM mission_control.host_ceiling WHERE tenant_id = $1::uuid
