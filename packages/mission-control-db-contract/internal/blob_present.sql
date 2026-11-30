-- 07-record, section 8, Function `blob_present(p_tenant_id uuid, p_hash text) -> boolean`: internal, no login.
-- Whether a blob of the hash is present for the tenant, from its row, with no network call (R-07-42). A read.
CREATE FUNCTION mission_control.blob_present(p_tenant_id uuid, p_hash text) RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  IF p_tenant_id IS DISTINCT FROM current_tenant() THEN
    RAISE EXCEPTION USING ERRCODE = 'MC710', MESSAGE = 'BLOB_TENANT_MISMATCH',
      DETAIL = json_build_object('tenant_id', p_tenant_id)::text;
  END IF;
  IF p_hash IS NULL OR p_hash !~ '^sha256:[0-9a-f]{64}$' THEN
    RETURN false;
  END IF;
  RETURN EXISTS (SELECT 1 FROM blob WHERE tenant_id = p_tenant_id AND hash = p_hash AND state = 'present');
END
$$;
