-- 10-sandbox-and-environment, section 8, Function `put_secret(p_tenant_id uuid, p_name text, p_sealed bytea,
-- p_key_id text, p_hosts text[], p_operation text, p_audit_id uuid, p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb,
-- p_request_id text) -> jsonb`: stores or replaces one secret, sealed by the caller (R-10-36), with its audit row.
CREATE FUNCTION mission_control.put_secret(p_tenant_id uuid, p_name text, p_sealed bytea, p_key_id text, p_hosts text[], p_operation text, p_audit_id uuid, p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb, p_request_id text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_created boolean;
BEGIN
  -- The first guard: the tenant is the transaction's.
  IF p_tenant_id IS NULL OR p_tenant_id IS DISTINCT FROM mission_control.current_tenant() THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'tenant', DETAIL = '{}';
  END IF;
  -- Guard 1: the name, the value, the hosts.
  IF p_name IS NULL OR p_name !~ '^[a-z][a-z0-9_]{0,63}$' THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA01', MESSAGE = 'SECRET_INVALID',
      DETAIL = json_build_object('reason', 'name')::text;
  END IF;
  IF p_sealed IS NULL OR octet_length(p_sealed) NOT BETWEEN 29 AND 40000
     OR p_key_id IS NULL OR p_key_id = '' OR char_length(p_key_id) > 64 THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA01', MESSAGE = 'SECRET_INVALID',
      DETAIL = json_build_object('reason', 'value')::text;
  END IF;
  IF p_hosts IS NULL OR cardinality(p_hosts) NOT BETWEEN 1 AND 32
     OR EXISTS (SELECT 1 FROM unnest(p_hosts) AS h(host)
                WHERE h.host IS NULL
                   OR (h.host <> 'localhost'
                       AND (char_length(h.host) > 253 OR h.host !~ '^(\*\.)?([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$'))) THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA01', MESSAGE = 'SECRET_INVALID',
      DETAIL = json_build_object('reason', 'hosts')::text;
  END IF;
  -- Guard 2: the act.
  IF p_operation IS NULL OR p_audit_id IS NULL OR p_subject_id IS NULL OR p_actor_chain IS NULL OR p_authority IS NULL
     OR p_request_id IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'act', DETAIL = '{}';
  END IF;
  -- Guard 3: at most 500 secrets.
  IF NOT EXISTS (SELECT 1 FROM mission_control.secret WHERE tenant_id = p_tenant_id AND name = p_name)
     AND (SELECT count(*) FROM mission_control.secret WHERE tenant_id = p_tenant_id) >= 500 THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA01', MESSAGE = 'SECRET_INVALID',
      DETAIL = json_build_object('reason', 'too_many')::text;
  END IF;
  INSERT INTO mission_control.secret AS s (tenant_id, name, state, sealed, key_id, hosts, created_at, changed_at,
    changed_by)
  VALUES (p_tenant_id, p_name, 'active', p_sealed, p_key_id, p_hosts, now(), now(), p_subject_id)
  ON CONFLICT (tenant_id, name) DO UPDATE
    SET state = 'active', sealed = EXCLUDED.sealed, key_id = EXCLUDED.key_id, hosts = EXCLUDED.hosts,
        changed_at = now(), changed_by = EXCLUDED.changed_by
  RETURNING (s.xmax = 0) INTO v_created;
  PERFORM mission_control.write_audit_row(p_audit_id, p_operation, p_request_id, p_subject_id, p_actor_chain,
    p_authority, NULL, NULL, NULL, 'secret_put',
    jsonb_build_object('name', p_name, 'hosts', to_jsonb(p_hosts), 'sealed_length', octet_length(p_sealed),
      'sealed_hash', 'sha256:' || encode(sha256(p_sealed), 'hex')), NULL);
  RETURN jsonb_build_object('name', p_name, 'created', v_created, 'hosts', to_jsonb(p_hosts));
END
$$;
