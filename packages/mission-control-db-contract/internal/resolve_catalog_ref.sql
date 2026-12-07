-- 08-agent-configuration, section 8, Function `resolve_catalog_ref`.
CREATE FUNCTION mission_control.resolve_catalog_ref(p_tenant_id uuid, p_ref text) RETURNS text
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  IF p_ref ~ '^[a-z][a-z0-9_]*:[a-z0-9][a-z0-9_-]*@latest$' THEN
    RETURN mission_control.resolve_latest_of(p_tenant_id, split_part(p_ref, ':', 1), split_part(split_part(p_ref, ':', 2), '@', 1));
  END IF;
  RETURN (SELECT ref FROM mission_control.catalog_item WHERE tenant_id = p_tenant_id AND ref = p_ref);
END
$$;
