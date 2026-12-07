-- 08-agent-configuration, section 8, Function `catalog_item_granted`.
CREATE FUNCTION mission_control.catalog_item_granted(p_tenant_id uuid, p_principal_id uuid, p_kind text, p_item text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
SELECT EXISTS (
  SELECT FROM mission_control.principal p
  WHERE p_tenant_id = mission_control.current_tenant() AND p.tenant_id = p_tenant_id AND p.id = p_principal_id
    AND p.revoked_at IS NULL AND (p.expires_at IS NULL OR p.expires_at > now())
    AND (p.catalog_items IS NULL OR p_kind || ':' || p_item = ANY(p.catalog_items))
);
$$;
