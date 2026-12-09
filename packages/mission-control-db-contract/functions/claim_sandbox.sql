-- 10-sandbox-and-environment, section 8, Function `claim_sandbox(p_tenant_id uuid, p_id text, p_provider text,
-- p_run_id uuid, p_unit_address text, p_attempt integer, p_recipe_hash text, p_size text, p_network text,
-- p_hosts text[], p_grants jsonb) -> jsonb`: inserts the row of one unit attempt's sandbox, or returns the one
-- that is there (R-10-10). Idempotent on the tenant and p_id.
CREATE FUNCTION mission_control.claim_sandbox(p_tenant_id uuid, p_id text, p_provider text, p_run_id uuid, p_unit_address text, p_attempt integer, p_recipe_hash text, p_size text, p_network text, p_hosts text[], p_grants jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_row mission_control.sandbox%ROWTYPE;
  v_created boolean := false;
BEGIN
  -- The first guard: the tenant is the transaction's.
  IF p_tenant_id IS NULL OR p_tenant_id IS DISTINCT FROM mission_control.current_tenant() THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'tenant', DETAIL = '{}';
  END IF;
  IF p_id IS NULL OR p_provider IS NULL OR p_run_id IS NULL OR p_unit_address IS NULL OR p_attempt IS NULL
     OR p_recipe_hash IS NULL OR p_size IS NULL OR p_network IS NULL OR p_hosts IS NULL OR p_grants IS NULL
     OR p_id !~ '^mc-[0-9a-f]{32}$'
     OR p_provider !~ '^[a-z][a-z0-9_]{0,31}$'
     OR p_recipe_hash !~ '^sha256:[0-9a-f]{64}$'
     OR p_attempt < 1
     OR p_size NOT IN ('small', 'medium', 'large')
     OR p_network NOT IN ('locked', 'networked')
     OR cardinality(p_hosts) > 64
     OR (p_network = 'locked' AND cardinality(p_hosts) > 0)
     OR EXISTS (SELECT 1 FROM unnest(p_hosts) AS h(host)
                WHERE h.host IS NULL OR char_length(h.host) > 253 OR h.host !~ '^(\*\.)?([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$')
     OR jsonb_typeof(p_grants) IS DISTINCT FROM 'array' OR jsonb_array_length(p_grants) > 16
     OR EXISTS (SELECT 1 FROM jsonb_array_elements(p_grants) AS g(grant_value)
                WHERE jsonb_typeof(g.grant_value) IS DISTINCT FROM 'object'
                   OR (SELECT array_agg(k ORDER BY k COLLATE "C") FROM jsonb_object_keys(g.grant_value) AS k)
                      IS DISTINCT FROM ARRAY['format', 'header', 'hosts', 'name']
                   OR jsonb_typeof(g.grant_value -> 'name') IS DISTINCT FROM 'string'
                   OR (g.grant_value ->> 'name') !~ '^[a-z][a-z0-9_]{0,63}$'
                   OR jsonb_typeof(g.grant_value -> 'header') IS DISTINCT FROM 'string'
                   OR jsonb_typeof(g.grant_value -> 'format') IS DISTINCT FROM 'string'
                   OR jsonb_typeof(g.grant_value -> 'hosts') IS DISTINCT FROM 'array'
                   OR jsonb_array_length(g.grant_value -> 'hosts') NOT BETWEEN 1 AND 8
                   OR EXISTS (SELECT 1 FROM jsonb_array_elements(g.grant_value -> 'hosts') AS gh(host)
                              WHERE jsonb_typeof(gh.host) IS DISTINCT FROM 'string'
                                 OR char_length(gh.host #>> '{}') > 253
                                 OR (gh.host #>> '{}') !~ '^(\*\.)?([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$')) THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'sandbox', DETAIL = '{}';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM mission_control.unit_attempt
                 WHERE tenant_id = p_tenant_id AND run_id = p_run_id AND address = p_unit_address
                   AND attempt = p_attempt) THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'attempt', DETAIL = '{}';
  END IF;
  SELECT * INTO v_row FROM mission_control.sandbox WHERE tenant_id = p_tenant_id AND id = p_id;
  IF FOUND AND (v_row.recipe_hash <> p_recipe_hash OR v_row.run_id <> p_run_id
                OR v_row.unit_address <> p_unit_address OR v_row.attempt <> p_attempt) THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'recipe', DETAIL = '{}';
  END IF;
  IF NOT FOUND THEN
    INSERT INTO mission_control.sandbox (tenant_id, id, provider, run_id, unit_address, attempt, recipe_hash, size,
      network, hosts, grants, state, created_at)
    VALUES (p_tenant_id, p_id, p_provider, p_run_id, p_unit_address, p_attempt, p_recipe_hash, p_size, p_network,
      p_hosts, p_grants, 'starting', now())
    ON CONFLICT (tenant_id, id) DO NOTHING;
    v_created := FOUND;
    SELECT * INTO v_row FROM mission_control.sandbox WHERE tenant_id = p_tenant_id AND id = p_id;
  END IF;
  RETURN jsonb_build_object('id', v_row.id, 'provider', v_row.provider, 'state', v_row.state,
    'recipe_hash', v_row.recipe_hash, 'created', v_created);
END
$$;
