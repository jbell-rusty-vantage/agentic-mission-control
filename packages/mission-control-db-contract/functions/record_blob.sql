-- 07-record, section 8, Function `record_blob(p_hash text, p_size bigint, p_media_type text, p_data_class text,
-- p_outside boolean) -> text`: the blob row, written by `put` after the bytes are stored (A3 steps 5 and 7), in
-- a transaction of its own (R-07-39). Returns the state the read saw, or null when it saw no row.
CREATE FUNCTION mission_control.record_blob(p_hash text, p_size bigint, p_media_type text, p_data_class text, p_outside boolean) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_tenant uuid := current_tenant();
  v_state text;
  v_size bigint;
BEGIN
  -- reading: a null p_outside is refused as BLOB_INVALID, so that no error outside the class MC rises from
  -- the column's NOT NULL; and so is a media type with an upper-case letter anywhere (its parameters too), so
  -- that BLOB_INVALID rises before the column's CHECK media_type = lower(media_type)
  IF p_hash IS NULL OR p_hash !~ '^sha256:[0-9a-f]{64}$'
     OR p_size IS NULL OR p_size < 0
     OR p_media_type IS NULL OR char_length(p_media_type) NOT BETWEEN 1 AND 255
     OR p_media_type !~ '^[a-z0-9][a-z0-9!#$&^_.+-]*/[a-z0-9][a-z0-9!#$&^_.+-]*(;.*)?$'
     OR p_media_type <> lower(p_media_type)
     OR p_outside IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC708', MESSAGE = 'BLOB_INVALID',
      DETAIL = json_build_object('hash', p_hash, 'size', p_size, 'media_type', p_media_type,
                                 'outside', p_outside)::text;
  END IF;

  SELECT state, size INTO v_state, v_size FROM blob
  WHERE tenant_id = v_tenant AND hash = p_hash
  FOR UPDATE;
  IF FOUND AND v_size <> p_size THEN
    RAISE EXCEPTION USING ERRCODE = 'MC709', MESSAGE = 'BLOB_SIZE_CONFLICT',
      DETAIL = json_build_object('hash', p_hash, 'size', p_size, 'stored_size', v_size)::text;
  END IF;

  -- One statement. The WHERE of DO UPDATE keeps a repeat with the same values from writing, and lets a row
  -- of another size through so that its size is returned and refused below.
  INSERT INTO blob AS b (tenant_id, hash, size, media_type, data_class, outside, state, created_at, state_at)
  VALUES (v_tenant, p_hash, p_size, p_media_type, p_data_class, p_outside, 'present', now(), now())
  ON CONFLICT (tenant_id, hash) DO UPDATE SET
    state = 'present',
    state_at = CASE WHEN b.state <> 'present' THEN now() ELSE b.state_at END,
    outside = b.outside OR EXCLUDED.outside,
    data_class = coalesce(b.data_class, EXCLUDED.data_class)
  WHERE b.state <> 'present'
     OR (EXCLUDED.outside AND NOT b.outside)
     OR (b.data_class IS NULL AND EXCLUDED.data_class IS NOT NULL)
     OR b.size <> EXCLUDED.size
  RETURNING b.size INTO v_size;
  IF FOUND AND v_size <> p_size THEN
    RAISE EXCEPTION USING ERRCODE = 'MC709', MESSAGE = 'BLOB_SIZE_CONFLICT',
      DETAIL = json_build_object('hash', p_hash, 'size', p_size, 'stored_size', v_size)::text;
  END IF;

  RETURN v_state;
END
$$;
