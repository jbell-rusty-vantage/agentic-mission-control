-- 06-provider-port-and-deep-agents-adapter, section 8, Function `claim_provider_session(p_thread_id text,
-- p_driver_drive integer, p_driver_attempt integer) -> boolean`: records the newest driver of a session before its
-- graph runs, the saver's claim. Returns true when it recorded the driver as new, false when the row held it.
-- Login: mc_unit.
-- reading: 06 lists no SQLSTATEs; MC603 checkpoint_key_invalid and MC604 checkpoint_driver_superseded are those
-- of put_provider_checkpoint.
CREATE FUNCTION mission_control.claim_provider_session(p_thread_id text, p_driver_drive integer,
  p_driver_attempt integer) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_tenant uuid := mission_control.current_tenant();
  v_inserted text;
  v_drive integer;
  v_attempt integer;
BEGIN
  IF p_thread_id IS NULL OR char_length(p_thread_id) NOT BETWEEN 1 AND 64
     OR p_driver_drive IS NULL OR p_driver_drive < 1 OR p_driver_attempt IS NULL OR p_driver_attempt < 1 THEN
    RAISE EXCEPTION USING ERRCODE = 'MC603', MESSAGE = 'checkpoint_key_invalid',
      DETAIL = json_build_object('thread_id', p_thread_id, 'driver_drive', p_driver_drive,
        'driver_attempt', p_driver_attempt)::text;
  END IF;

  -- inserted with the driver when there is none
  INSERT INTO mission_control.provider_session (tenant_id, thread_id, driver_drive, driver_attempt)
  VALUES (v_tenant, p_thread_id, p_driver_drive, p_driver_attempt)
  ON CONFLICT (tenant_id, thread_id) DO NOTHING
  RETURNING thread_id INTO v_inserted;
  IF v_inserted IS NOT NULL THEN
    RETURN true;
  END IF;

  SELECT driver_drive, driver_attempt INTO v_drive, v_attempt
  FROM mission_control.provider_session
  WHERE tenant_id = v_tenant AND thread_id = p_thread_id
  FOR UPDATE;
  IF (v_drive, v_attempt) > (p_driver_drive, p_driver_attempt) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC604', MESSAGE = 'checkpoint_driver_superseded',
      DETAIL = json_build_object('thread_id', p_thread_id, 'driver', json_build_array(v_drive, v_attempt),
        'given', json_build_array(p_driver_drive, p_driver_attempt))::text;
  END IF;
  IF (v_drive, v_attempt) = (p_driver_drive, p_driver_attempt) THEN
    RETURN false;
  END IF;

  -- the given driver is newer: its driver and claimed_at replaced
  UPDATE mission_control.provider_session
  SET driver_drive = p_driver_drive, driver_attempt = p_driver_attempt, claimed_at = now()
  WHERE tenant_id = v_tenant AND thread_id = p_thread_id;
  RETURN true;
END
$$;
