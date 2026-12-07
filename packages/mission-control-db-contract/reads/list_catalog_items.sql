-- 08-agent-configuration, section 8, Read `list_catalog_items.sql`: bounded keyset page.
-- parameters: p_tenant_id uuid, p_kind text, p_state text, p_after_kind text, p_after_item text, p_after_version_key text, p_limit integer, p_principal_id uuid
SELECT kind, item, version, version_key, ref, hash, state, admitted, runnable, publisher_id, created_at,
       (ref = mission_control.resolve_latest_of(tenant_id, kind, item)) AS newest
FROM mission_control.catalog_item
WHERE tenant_id = $1::uuid
  AND mission_control.catalog_item_granted(tenant_id, $8::uuid, kind, item)
  AND ($2::text IS NULL OR kind = $2::text)
  AND ($3::text IS NULL OR state = $3::text)
  AND ($4::text IS NULL OR (kind COLLATE "C", item COLLATE "C") > ($4::text, $5::text)
       OR (kind = $4::text AND item = $5::text AND version_key COLLATE "C" < $6::text COLLATE "C"))
ORDER BY kind COLLATE "C", item COLLATE "C", version_key COLLATE "C" DESC
LIMIT $7::integer;
