-- Does a grant copied into an audit row hold an operation, under its name now or a name it had?
-- An audit row keeps the names of its day (PROPOSAL decision 13).
CREATE FUNCTION mission_control.operation_granted_in(p_stored jsonb, p_operation text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
  SELECT jsonb_typeof(p_stored) = 'array' AND (
    p_stored ? p_operation
    OR EXISTS (SELECT 1 FROM mission_control.operation_rename r
               WHERE r.tenant_id = mission_control.current_tenant()
                 AND r.new_name = p_operation AND p_stored ? r.old_name))
$$;
