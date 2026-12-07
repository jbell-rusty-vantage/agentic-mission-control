-- 08-agent-configuration, section 8, Function `catalog_item_granted`.
CREATE FUNCTION mission_control.catalog_item_granted(p_tenant_id uuid, p_principal_id uuid, p_kind text, p_item text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
SELECT true;
$$;
