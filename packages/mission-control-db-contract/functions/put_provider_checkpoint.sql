-- 06-provider-port-and-deep-agents-adapter, section 8, Function `put_provider_checkpoint(...) -> boolean`: writes
-- one checkpoint, the saver's aput; replaces body, body hash, body type, metadata and parent on a repeat of the key,
-- and records the use of a body held in Blob custody. Returns true when it inserted, false when it replaced.
-- Login: mc_unit.
-- reading: 06 lists no SQLSTATEs; MC601 checkpoint_body_invalid, MC602 checkpoint_blob_missing,
-- MC603 checkpoint_key_invalid, MC604 checkpoint_driver_superseded are this file's.
CREATE FUNCTION mission_control.put_provider_checkpoint(p_thread_id text, p_checkpoint_ns text, p_checkpoint_id text,
  p_parent_checkpoint_id text, p_run_id uuid, p_unit_address text, p_attempt integer, p_session integer,
  p_body bytea, p_body_hash text, p_body_type text, p_metadata jsonb, p_driver_drive integer,
  p_driver_attempt integer) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_tenant uuid := mission_control.current_tenant();
  v_drive integer;
  v_attempt integer;
  v_inserted boolean;
BEGIN
  -- guard 1: exactly one of body and body hash; a body at most 1,048,576 bytes
  IF (p_body IS NULL) = (p_body_hash IS NULL)
     OR (p_body IS NOT NULL AND octet_length(p_body) > 1048576) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC601', MESSAGE = 'checkpoint_body_invalid',
      DETAIL = json_build_object('thread_id', p_thread_id, 'checkpoint_id', p_checkpoint_id,
        'body_bytes', octet_length(p_body), 'body_hash', p_body_hash)::text;
  END IF;
  -- guard 2: a body hash names a present blob of the tenant
  IF p_body_hash IS NOT NULL AND NOT mission_control.blob_present(v_tenant, p_body_hash) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC602', MESSAGE = 'checkpoint_blob_missing',
      DETAIL = json_build_object('body_hash', p_body_hash)::text;
  END IF;
  -- guard 3: attempt and session at least 1; thread id 1 to 64 characters
  IF p_attempt IS NULL OR p_attempt < 1 OR p_session IS NULL OR p_session < 1
     OR p_thread_id IS NULL OR char_length(p_thread_id) NOT BETWEEN 1 AND 64 THEN
    RAISE EXCEPTION USING ERRCODE = 'MC603', MESSAGE = 'checkpoint_key_invalid',
      DETAIL = json_build_object('guard', 3, 'thread_id', p_thread_id, 'attempt', p_attempt,
        'session', p_session)::text;
  END IF;
  -- guard 4: the session's row holds this driver
  SELECT driver_drive, driver_attempt INTO v_drive, v_attempt
  FROM mission_control.provider_session
  WHERE tenant_id = v_tenant AND thread_id = p_thread_id;
  IF FOUND AND (v_drive, v_attempt) > (p_driver_drive, p_driver_attempt) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC604', MESSAGE = 'checkpoint_driver_superseded',
      DETAIL = json_build_object('thread_id', p_thread_id, 'driver', json_build_array(v_drive, v_attempt),
        'given', json_build_array(p_driver_drive, p_driver_attempt))::text;
  END IF;
  IF NOT FOUND OR (v_drive, v_attempt) IS DISTINCT FROM (p_driver_drive, p_driver_attempt) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC603', MESSAGE = 'checkpoint_key_invalid',
      DETAIL = json_build_object('guard', 4, 'thread_id', p_thread_id,
        'driver', CASE WHEN v_drive IS NULL THEN NULL ELSE json_build_array(v_drive, v_attempt) END,
        'given', json_build_array(p_driver_drive, p_driver_attempt))::text;
  END IF;

  -- write: one row; on a conflict of the key, replace body, body hash, body type, metadata and parent
  INSERT INTO mission_control.provider_checkpoint AS c (tenant_id, thread_id, checkpoint_ns, checkpoint_id,
    parent_checkpoint_id, run_id, unit_address, attempt, session, body, body_hash, body_type, metadata)
  VALUES (v_tenant, p_thread_id, p_checkpoint_ns, p_checkpoint_id, p_parent_checkpoint_id, p_run_id,
    p_unit_address, p_attempt, p_session, p_body, p_body_hash, p_body_type, p_metadata)
  ON CONFLICT (tenant_id, thread_id, checkpoint_ns, checkpoint_id) DO UPDATE
    SET body = EXCLUDED.body,
        body_hash = EXCLUDED.body_hash,
        body_type = EXCLUDED.body_type,
        metadata = EXCLUDED.metadata,
        parent_checkpoint_id = EXCLUDED.parent_checkpoint_id
  RETURNING (c.xmax = 0) INTO v_inserted;

  -- then the blob's use, in the same transaction
  IF p_body_hash IS NOT NULL THEN
    PERFORM mission_control.use_blob(v_tenant, p_body_hash, 'provider_checkpoint',
      p_thread_id || '/' || p_checkpoint_ns || '/' || p_checkpoint_id);
  END IF;

  RETURN v_inserted;
END
$$;
