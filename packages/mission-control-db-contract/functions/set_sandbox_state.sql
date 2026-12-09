-- 10-sandbox-and-environment, section 8, Function `set_sandbox_state(p_tenant_id uuid, p_id text, p_state text,
-- p_exit_address inet) -> jsonb`: moves one sandbox's row (R-10-12). Idempotent on the tenant, p_id and p_state.
CREATE FUNCTION mission_control.set_sandbox_state(p_tenant_id uuid, p_id text, p_state text, p_exit_address inet) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_state text;
  v_address inet;
BEGIN
  -- The first guard: the tenant is the transaction's.
  IF p_tenant_id IS NULL OR p_tenant_id IS DISTINCT FROM mission_control.current_tenant() THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'tenant', DETAIL = '{}';
  END IF;
  IF p_id IS NULL OR p_state IS NULL OR p_state NOT IN ('running', 'stopped', 'released', 'failed') THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'sandbox', DETAIL = '{}';
  END IF;
  SELECT state INTO v_state FROM mission_control.sandbox WHERE tenant_id = p_tenant_id AND id = p_id FOR UPDATE;
  IF v_state IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'sandbox', DETAIL = '{}';
  END IF;
  IF v_state IN ('released', 'failed') AND p_state <> v_state THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'state', DETAIL = '{}';
  END IF;
  v_address := CASE WHEN p_state = 'running' THEN p_exit_address END;
  UPDATE mission_control.sandbox
  SET state = p_state,
      exit_address = v_address,
      address_at = CASE WHEN v_address IS NULL THEN NULL
                        WHEN exit_address IS NOT DISTINCT FROM v_address AND address_at IS NOT NULL THEN address_at
                        ELSE now() END,
      started_at = CASE WHEN p_state = 'running' AND started_at IS NULL THEN now() ELSE started_at END,
      released_at = CASE WHEN p_state IN ('released', 'failed') AND released_at IS NULL THEN now()
                         ELSE released_at END
  WHERE tenant_id = p_tenant_id AND id = p_id;
  RETURN jsonb_build_object('id', p_id, 'state', p_state);
END
$$;
