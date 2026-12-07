-- 08-agent-configuration, section 8, Function `resolve_latest_of`.
CREATE FUNCTION mission_control.resolve_latest_of(p_tenant_id uuid, p_kind text, p_item text) RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
SELECT ref FROM mission_control.catalog_item
WHERE tenant_id = p_tenant_id AND kind = p_kind AND item = p_item
ORDER BY (state = 'active' AND admitted) DESC, version_key COLLATE "C" DESC LIMIT 1;
$$;
