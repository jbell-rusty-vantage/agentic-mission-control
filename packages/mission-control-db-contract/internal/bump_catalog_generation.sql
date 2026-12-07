-- 08-agent-configuration, section 8, Function `bump_catalog_generation`.
CREATE FUNCTION mission_control.bump_catalog_generation(p_tenant_id uuid) RETURNS bigint
LANGUAGE sql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
INSERT INTO mission_control.catalog_head (tenant_id, generation, changed_at) VALUES (p_tenant_id, 1, now())
ON CONFLICT (tenant_id) DO UPDATE SET generation = catalog_head.generation + 1, changed_at = now()
RETURNING generation;
$$;
