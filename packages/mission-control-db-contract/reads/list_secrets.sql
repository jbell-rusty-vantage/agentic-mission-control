-- 10-sandbox-and-environment, section 8, Read `list_secrets.sql`: a page of the tenant's secrets by name, never `sealed`.
-- parameters: tenant_id uuid, after text, row_limit integer
SELECT name, state, hosts, changed_at
FROM mission_control.secret
WHERE tenant_id = $1::uuid AND name COLLATE "C" > $2::text COLLATE "C"
ORDER BY name COLLATE "C"
LIMIT $3::integer
