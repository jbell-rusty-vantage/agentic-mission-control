-- 10-sandbox-and-environment, section 8, Read `orphan_sandboxes.sql`: the sandboxes the sweep releases (R-10-12).
-- parameters: tenant_id uuid, row_limit integer
SELECT s.id, s.provider
FROM mission_control.sandbox AS s
JOIN mission_control.unit_attempt AS a
  ON a.tenant_id = s.tenant_id AND a.run_id = s.run_id
 AND a.address = s.unit_address AND a.attempt = s.attempt
WHERE s.tenant_id = $1::uuid
  AND s.state NOT IN ('released', 'failed')
  AND a.settled_at IS NOT NULL
  AND a.settled_at < now() - interval '10 minutes'
ORDER BY s.created_at, s.id COLLATE "C"
LIMIT $2::integer
