-- 07-record, section 8, Function `mark_blob_lost(p_hash text) -> text`: the mark of R-07-41, called by `get`
-- (A4 step 6): a `present` row of the hash becomes `lost`. Returns the row's state after the call, or null.
CREATE FUNCTION mission_control.mark_blob_lost(p_hash text) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_tenant uuid := current_tenant();
  v_state text;
BEGIN
  IF p_hash IS NULL OR p_hash !~ '^sha256:[0-9a-f]{64}$' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC708', MESSAGE = 'BLOB_INVALID',
      DETAIL = json_build_object('hash', p_hash)::text;
  END IF;
  UPDATE blob SET state = 'lost', state_at = now()
  WHERE tenant_id = v_tenant AND hash = p_hash AND state = 'present'
  RETURNING state INTO v_state;
  IF NOT FOUND THEN
    SELECT state INTO v_state FROM blob WHERE tenant_id = v_tenant AND hash = p_hash;
  END IF;
  RETURN v_state;
END
$$;
