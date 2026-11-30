-- 05-engine, section 8, Function `record_session_started(p_run_id uuid, p_address text, p_attempt integer,
-- p_session integer, p_configuration_hash text, p_instruction_hash text, p_tools_hash text, p_placements jsonb)
-- -> boolean`: records one session of an attempt, its first start and its alive mark. Never a status. True
-- when this call recorded the session, false for a repeat with the same values.
CREATE FUNCTION mission_control.record_session_started(p_run_id uuid, p_address text, p_attempt integer,
                                                       p_session integer, p_configuration_hash text,
                                                       p_instruction_hash text, p_tools_hash text,
                                                       p_placements jsonb) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_a mission_control.unit_attempt%ROWTYPE;
  v_el jsonb;
BEGIN
  SELECT * INTO v_a FROM mission_control.unit_attempt
   WHERE run_id = p_run_id AND address = p_address AND attempt = p_attempt
   FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'MC506', MESSAGE = 'UNIT_UNKNOWN',
      DETAIL = json_build_object('run_id', p_run_id, 'address', p_address, 'attempt', p_attempt)::text;
  END IF;
  IF v_a.settled_at IS NOT NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC507', MESSAGE = 'ATTEMPT_SETTLED',
      DETAIL = json_build_object('run_id', p_run_id, 'address', p_address, 'attempt', p_attempt)::text;
  END IF;
  SELECT e INTO v_el FROM jsonb_array_elements(v_a.sessions) AS e
   WHERE (e->>'session')::integer = p_session
   LIMIT 1;
  IF v_el IS NOT NULL THEN
    IF v_el->>'configuration_hash' IS NOT DISTINCT FROM p_configuration_hash
       AND v_el->>'instruction_hash' IS NOT DISTINCT FROM p_instruction_hash
       AND v_el->>'tools_hash' IS NOT DISTINCT FROM p_tools_hash
       AND v_el->'placements' IS NOT DISTINCT FROM p_placements THEN
      RETURN false;
    END IF;
    RAISE EXCEPTION USING ERRCODE = 'MC508', MESSAGE = 'SESSION_CONFLICT',
      DETAIL = json_build_object('run_id', p_run_id, 'address', p_address, 'attempt', p_attempt,
                                 'session', p_session)::text;
  END IF;
  UPDATE mission_control.unit_attempt
     SET sessions = sessions || jsonb_build_array(jsonb_build_object(
           'session', p_session, 'configuration_hash', p_configuration_hash,
           'instruction_hash', p_instruction_hash, 'tools_hash', p_tools_hash,
           'placements', p_placements, 'started_at', now())),
         session_started_at = COALESCE(session_started_at, now()),
         alive_at = now()
   WHERE run_id = p_run_id AND address = p_address AND attempt = p_attempt;
  RETURN true;
END
$$;
