-- 07-record, section 8, Function `use_blob(p_tenant_id uuid, p_hash text, p_holder text, p_holder_id text)
-- -> boolean`: internal, no login. Records that a row uses a blob, in the naming function's transaction
-- (R-07-42; FV-D95). Returns true when it inserted the row.
CREATE FUNCTION mission_control.use_blob(p_tenant_id uuid, p_hash text, p_holder text, p_holder_id text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  IF p_tenant_id IS DISTINCT FROM current_tenant() THEN
    RAISE EXCEPTION USING ERRCODE = 'MC710', MESSAGE = 'BLOB_TENANT_MISMATCH',
      DETAIL = json_build_object('tenant_id', p_tenant_id)::text;
  END IF;
  -- reading: the guard checks the holder and the holder id; a hash out of its pattern is answered by
  -- blob_present (false), so it earns BLOB_MISSING, as the function's own guard orders them
  IF p_holder IS NULL OR p_holder !~ '^[a-z][a-z0-9_]{0,62}$'
     OR p_holder_id IS NULL OR char_length(p_holder_id) NOT BETWEEN 1 AND 1000 THEN
    RAISE EXCEPTION USING ERRCODE = 'MC708', MESSAGE = 'BLOB_INVALID',
      DETAIL = json_build_object('holder', p_holder, 'holder_id', p_holder_id)::text;
  END IF;
  IF NOT blob_present(p_tenant_id, p_hash) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC707', MESSAGE = 'BLOB_MISSING',
      DETAIL = json_build_object('hash', p_hash, 'holder', p_holder, 'holder_id', p_holder_id)::text;
  END IF;
  INSERT INTO blob_use (tenant_id, hash, holder, holder_id, created_at)
  VALUES (p_tenant_id, p_hash, p_holder, p_holder_id, now())
  ON CONFLICT DO NOTHING;
  RETURN FOUND;
END
$$;
