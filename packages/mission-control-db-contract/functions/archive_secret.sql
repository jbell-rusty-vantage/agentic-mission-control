-- 10-sandbox-and-environment, section 8, Function `archive_secret(p_tenant_id uuid, p_name text, p_operation text, p_audit_id uuid,
-- p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb, p_request_id text) -> jsonb`: purges one secret's
-- value and keeps its record (R-10-36). Idempotent on the tenant and the name.
CREATE FUNCTION mission_control.archive_secret(p_tenant_id uuid, p_name text, p_operation text, p_audit_id uuid, p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb, p_request_id text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_state text;
BEGIN
  -- The first guard: the tenant is the transaction's.
  IF p_tenant_id IS NULL OR p_tenant_id IS DISTINCT FROM mission_control.current_tenant() THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'tenant', DETAIL = '{}';
  END IF;
  IF p_name IS NULL OR p_name !~ '^[a-z][a-z0-9_]{0,63}$' THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA01', MESSAGE = 'SECRET_INVALID',
      DETAIL = json_build_object('reason', 'name')::text;
  END IF;
  IF p_operation IS NULL OR p_audit_id IS NULL OR p_subject_id IS NULL OR p_actor_chain IS NULL OR p_authority IS NULL
     OR p_request_id IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'act', DETAIL = '{}';
  END IF;
  SELECT state INTO v_state FROM mission_control.secret
  WHERE tenant_id = p_tenant_id AND name = p_name FOR UPDATE;
  IF v_state IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA02', MESSAGE = 'SECRET_NOT_FOUND',
      DETAIL = json_build_object('name', p_name)::text;
  END IF;
  -- A repeat writes nothing.
  IF v_state = 'active' THEN
    UPDATE mission_control.secret
    SET state = 'archived', sealed = NULL, key_id = NULL, changed_at = now(), changed_by = p_subject_id
    WHERE tenant_id = p_tenant_id AND name = p_name;
    PERFORM mission_control.write_audit_row(p_audit_id, p_operation, p_request_id, p_subject_id,
      p_actor_chain, p_authority, NULL, NULL, NULL, 'secret_archived', jsonb_build_object('name', p_name), NULL);
  END IF;
  RETURN jsonb_build_object('name', p_name, 'state', 'archived');
END
$$;
