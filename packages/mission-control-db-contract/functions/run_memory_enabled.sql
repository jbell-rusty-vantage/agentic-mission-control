-- Return the sealed parent switch for a covered launch without reading memory contents.
CREATE FUNCTION mission_control.run_memory_enabled(p_run_id uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
 SELECT coalesce(p.enabled,true) FROM mission_control.run r LEFT JOIN mission_control.run_memory_policy p ON p.run_id=r.id
 WHERE r.id=p_run_id AND r.tenant_id=mission_control.current_tenant()
$$;
