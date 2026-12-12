-- 10-sandbox-and-environment, section 8, Function `set_host_ceiling(p_tenant_id uuid, p_hosts text[], p_audit_id
-- uuid, p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb, p_request_id text) -> jsonb`: sets the tenant's
-- host ceiling (R-10-76), with its audit row.
CREATE FUNCTION mission_control.set_host_ceiling(p_tenant_id uuid, p_hosts text[], p_operation text, p_audit_id uuid, p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb, p_request_id text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  -- The first guard: the tenant is the transaction's.
  IF p_tenant_id IS NULL OR p_tenant_id IS DISTINCT FROM mission_control.current_tenant() THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'tenant', DETAIL = '{}';
  END IF;
  IF p_hosts IS NULL
     OR EXISTS (SELECT 1 FROM unnest(p_hosts) AS h(host)
                WHERE h.host IS NULL
                   OR NOT ((h.host = '*' AND cardinality(p_hosts) = 1)
                           OR (char_length(h.host) <= 253 AND h.host ~ '^(\*\.)?([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$'))) THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA03', MESSAGE = 'HOST_CEILING_INVALID',
      DETAIL = json_build_object('reason', 'pattern')::text;
  END IF;
  IF cardinality(p_hosts) > 256 THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA03', MESSAGE = 'HOST_CEILING_INVALID',
      DETAIL = json_build_object('reason', 'too_many')::text;
  END IF;
  IF p_operation IS NULL OR p_audit_id IS NULL OR p_subject_id IS NULL OR p_actor_chain IS NULL OR p_authority IS NULL
     OR p_request_id IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'act', DETAIL = '{}';
  END IF;
  INSERT INTO mission_control.host_ceiling (tenant_id, hosts, changed_at, changed_by)
  VALUES (p_tenant_id, p_hosts, now(), p_subject_id)
  ON CONFLICT (tenant_id) DO UPDATE SET hosts = EXCLUDED.hosts, changed_at = now(), changed_by = EXCLUDED.changed_by;
  PERFORM mission_control.write_audit_row(p_audit_id, p_operation, p_request_id, p_subject_id,
    p_actor_chain, p_authority, NULL, NULL, NULL, 'host_ceiling_set', jsonb_build_object('hosts', to_jsonb(p_hosts)),
    NULL);
  RETURN jsonb_build_object('hosts', to_jsonb(p_hosts));
END
$$;
