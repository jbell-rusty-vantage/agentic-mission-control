-- 03-manifest-and-compiler, section 8, Function `record_lock(p_tenant_id uuid, p_hash text, p_entries jsonb,
-- p_written_by text, p_subject_id uuid) -> text`: writes one lock, content-addressed by its hash, in its caller's
-- transaction, and returns p_hash. Internal: no login is granted it (record_check and 04's start_unattended call it).
-- reading: 03 names no refusal code or SQLSTATE for its guards; LOCK_INVALID (MC302) for guards 1 to 4 and
-- LOCK_ENTRIES_CONFLICT (MC303) for write step 2 are this file's.
CREATE FUNCTION mission_control.record_lock(p_tenant_id uuid, p_hash text, p_entries jsonb, p_written_by text,
  p_subject_id uuid) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_key text;
  v_value jsonb;
  v_inserted text;
  v_stored jsonb;
BEGIN
  -- guard 1: the hash pattern
  IF p_hash IS NULL OR p_hash !~ '^sha256:[0-9a-f]{64}$' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC302', MESSAGE = 'LOCK_INVALID',
      DETAIL = json_build_object('guard', 1, 'field', 'hash', 'value', p_hash)::text;
  END IF;
  -- guard 2: entries is an object; each value is an object with the five keys, written equal to its key,
  -- hash in the hash pattern. An empty object is allowed.
  IF p_entries IS NULL OR jsonb_typeof(p_entries) <> 'object' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC302', MESSAGE = 'LOCK_INVALID',
      DETAIL = json_build_object('guard', 2, 'field', 'entries')::text;
  END IF;
  FOR v_key, v_value IN SELECT key, value FROM jsonb_each(p_entries) LOOP
    -- reading: "an object with the keys ..." read as exactly those five keys
    IF jsonb_typeof(v_value) <> 'object'
       OR (SELECT array_agg(k ORDER BY k) FROM jsonb_object_keys(v_value) AS k)
          IS DISTINCT FROM ARRAY['exact', 'footprint', 'hash', 'tool_definitions', 'written']
       OR v_value -> 'written' IS DISTINCT FROM to_jsonb(v_key)
       OR jsonb_typeof(v_value -> 'hash') IS DISTINCT FROM 'string'
       OR (v_value ->> 'hash') !~ '^sha256:[0-9a-f]{64}$' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC302', MESSAGE = 'LOCK_INVALID',
        DETAIL = json_build_object('guard', 2, 'field', 'entries', 'key', v_key)::text;
    END IF;
  END LOOP;
  -- guard 3: the writer
  IF p_written_by IS NULL OR p_written_by NOT IN ('draft_check', 'unattended_start') THEN
    RAISE EXCEPTION USING ERRCODE = 'MC302', MESSAGE = 'LOCK_INVALID',
      DETAIL = json_build_object('guard', 3, 'field', 'written_by', 'value', p_written_by)::text;
  END IF;
  -- guard 4: tenant and subject
  IF p_tenant_id IS NULL OR p_subject_id IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC302', MESSAGE = 'LOCK_INVALID',
      DETAIL = json_build_object('guard', 4, 'field',
        CASE WHEN p_tenant_id IS NULL THEN 'tenant_id' ELSE 'subject_id' END)::text;
  END IF;

  -- write 1: insert, or nothing on a conflict of (tenant_id, hash)
  INSERT INTO mission_control.lock (tenant_id, hash, entries, written_by, subject_id)
  VALUES (p_tenant_id, p_hash, p_entries, p_written_by, p_subject_id)
  ON CONFLICT (tenant_id, hash) DO NOTHING
  RETURNING hash INTO v_inserted;

  -- write 2: when nothing was inserted, the stored entries must equal p_entries as jsonb
  IF v_inserted IS NULL THEN
    SELECT entries INTO v_stored FROM mission_control.lock
    WHERE tenant_id = p_tenant_id AND hash = p_hash;
    IF v_stored IS DISTINCT FROM p_entries THEN
      RAISE EXCEPTION USING ERRCODE = 'MC303', MESSAGE = 'LOCK_ENTRIES_CONFLICT',
        DETAIL = json_build_object('tenant_id', p_tenant_id, 'hash', p_hash)::text;
    END IF;
  END IF;

  RETURN p_hash;
END
$$;
