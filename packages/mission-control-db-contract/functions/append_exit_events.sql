-- 10-sandbox-and-environment, section 8, Function `append_exit_events(p_tenant_id uuid, p_events jsonb) ->
-- integer`: writes a batch of the exit's events (R-10-31). Idempotent on each event's id.
CREATE FUNCTION mission_control.append_exit_events(p_tenant_id uuid, p_events jsonb) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_event jsonb;
  v_at timestamptz;
  v_count integer := 0;
  v_one integer;
BEGIN
  -- The first guard: the tenant is the transaction's.
  IF p_tenant_id IS NULL OR p_tenant_id IS DISTINCT FROM mission_control.current_tenant() THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'tenant', DETAIL = '{}';
  END IF;
  IF jsonb_typeof(p_events) IS DISTINCT FROM 'array' OR jsonb_array_length(p_events) NOT BETWEEN 1 AND 500 THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'events', DETAIL = '{}';
  END IF;
  FOR v_event IN SELECT value FROM jsonb_array_elements(p_events) LOOP
    IF jsonb_typeof(v_event) IS DISTINCT FROM 'object'
       OR (SELECT array_agg(k ORDER BY k COLLATE "C") FROM jsonb_object_keys(v_event) AS k)
          IS DISTINCT FROM ARRAY['at', 'fixture', 'host', 'id', 'outcome', 'sandbox_id', 'secrets']
       OR jsonb_typeof(v_event -> 'id') IS DISTINCT FROM 'string'
       OR (v_event ->> 'id') !~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
       OR jsonb_typeof(v_event -> 'sandbox_id') IS DISTINCT FROM 'string'
       OR (v_event ->> 'sandbox_id') !~ '^mc-[0-9a-f]{32}$'
       OR jsonb_typeof(v_event -> 'at') IS DISTINCT FROM 'string'
       OR jsonb_typeof(v_event -> 'host') IS DISTINCT FROM 'string'
       OR char_length(v_event ->> 'host') > 253
       OR jsonb_typeof(v_event -> 'outcome') IS DISTINCT FROM 'string'
       OR (v_event ->> 'outcome') NOT IN ('keyed', 'host_not_granted', 'own_host', 'ceiling', 'private_address',
                                         'not_a_host', 'no_address', 'host_mismatch', 'port')
       OR jsonb_typeof(v_event -> 'secrets') IS DISTINCT FROM 'array'
       OR EXISTS (SELECT 1 FROM jsonb_array_elements(v_event -> 'secrets') AS s(name)
                  WHERE jsonb_typeof(s.name) IS DISTINCT FROM 'string' OR (s.name #>> '{}') !~ '^[a-z][a-z0-9_]{0,63}$')
       OR ((v_event ->> 'outcome') <> 'keyed' AND jsonb_array_length(v_event -> 'secrets') > 0)
       OR jsonb_typeof(v_event -> 'fixture') IS DISTINCT FROM 'boolean' THEN
      RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'events', DETAIL = '{}';
    END IF;
    BEGIN
      v_at := (v_event ->> 'at')::timestamptz;
    EXCEPTION WHEN others THEN
      RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'events', DETAIL = '{}';
    END;
    IF NOT EXISTS (SELECT 1 FROM mission_control.sandbox
                   WHERE tenant_id = p_tenant_id AND id = v_event ->> 'sandbox_id') THEN
      RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'events', DETAIL = '{}';
    END IF;
  END LOOP;
  FOR v_event IN SELECT value FROM jsonb_array_elements(p_events) LOOP
    INSERT INTO mission_control.exit_event (tenant_id, id, sandbox_id, at, host, outcome, secrets, fixture)
    VALUES (p_tenant_id, (v_event ->> 'id')::uuid, v_event ->> 'sandbox_id', (v_event ->> 'at')::timestamptz,
      v_event ->> 'host', v_event ->> 'outcome',
      ARRAY(SELECT jsonb_array_elements_text(v_event -> 'secrets')), (v_event ->> 'fixture')::boolean)
    ON CONFLICT (id) DO NOTHING;
    GET DIAGNOSTICS v_one = ROW_COUNT;
    v_count := v_count + v_one;
  END LOOP;
  RETURN v_count;
END
$$;
