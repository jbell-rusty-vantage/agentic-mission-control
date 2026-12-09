-- 10-sandbox-and-environment, section 8, Function `read_sandbox_exit(p_address inet) -> jsonb`: what the exit may
-- do for the sandbox at one address (R-10-26). Installation-scoped: the exit serves every tenant's sandboxes and
-- learns the tenant from the row its caller's address names. Writes nothing.
CREATE FUNCTION mission_control.read_sandbox_exit(p_address inet) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_result jsonb;
BEGIN
  IF p_address IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'sandbox', DETAIL = '{}';
  END IF;
  SELECT jsonb_build_object('tenant_id', s.tenant_id, 'application', t.application, 'id', s.id,
           'hosts', to_jsonb(s.hosts), 'grants', s.grants)
  INTO v_result
  FROM mission_control.sandbox AS s
  JOIN mission_control.tenant AS t ON t.id = s.tenant_id
  WHERE s.state = 'running' AND s.exit_address = p_address
  ORDER BY s.address_at DESC
  LIMIT 1;
  RETURN v_result;
END
$$;
