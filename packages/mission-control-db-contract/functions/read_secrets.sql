-- 10-sandbox-and-environment, section 8, Function `read_secrets(p_tenant_id uuid, p_names text[]) -> jsonb`: the
-- rows of the named secrets with their sealed values, base64 (R-10-34). Writes nothing.
CREATE FUNCTION mission_control.read_secrets(p_tenant_id uuid, p_names text[]) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_result jsonb;
BEGIN
  -- The first guard: the tenant is the transaction's.
  IF p_tenant_id IS NULL OR p_tenant_id IS DISTINCT FROM mission_control.current_tenant() THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'tenant', DETAIL = '{}';
  END IF;
  IF p_names IS NULL OR cardinality(p_names) > 64
     OR EXISTS (SELECT 1 FROM unnest(p_names) AS n(name) WHERE n.name IS NULL OR n.name !~ '^[a-z][a-z0-9_]{0,63}$') THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA01', MESSAGE = 'SECRET_INVALID',
      DETAIL = json_build_object('reason', 'name')::text;
  END IF;
  SELECT coalesce(jsonb_object_agg(s.name, jsonb_build_object(
           'state', s.state, 'hosts', to_jsonb(s.hosts),
           'sealed', CASE WHEN s.sealed IS NULL THEN NULL ELSE translate(encode(s.sealed, 'base64'), E'\n', '') END,
           'key_id', s.key_id)), '{}'::jsonb)
  INTO v_result
  FROM mission_control.secret AS s
  WHERE s.tenant_id = p_tenant_id AND s.name = ANY (p_names);
  RETURN v_result;
END
$$;
