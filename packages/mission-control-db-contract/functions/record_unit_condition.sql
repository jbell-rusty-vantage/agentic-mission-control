-- 05-engine, section 8, Function `record_unit_condition(p_run_id uuid, p_address text, p_attempt integer,
-- p_session integer, p_wait_id text, p_condition text) -> boolean`: appends what happened to a unit at its
-- boundary, for the next tick to decide. Never a status. True when this call appended the element.
CREATE FUNCTION mission_control.record_unit_condition(p_run_id uuid, p_address text, p_attempt integer,
                                                      p_session integer, p_wait_id text, p_condition text)
RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_a mission_control.unit_attempt%ROWTYPE;
BEGIN
  IF p_condition IS NULL OR p_condition NOT IN ('waiting', 'paused', 'resumed')
     OR p_wait_id IS NULL OR char_length(p_wait_id) NOT BETWEEN 1 AND 200 THEN
    RAISE EXCEPTION USING ERRCODE = 'MC599', MESSAGE = 'condition_invalid',
      DETAIL = json_build_object('condition', p_condition, 'wait_id_length', char_length(p_wait_id))::text;
  END IF;
  PERFORM pg_advisory_xact_lock(hashtextextended('scopes:'||p_run_id,0));
  SELECT * INTO v_a FROM mission_control.unit_attempt
   WHERE run_id = p_run_id AND address = p_address AND attempt = p_attempt
   FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'MC506', MESSAGE = 'UNIT_UNKNOWN',
      DETAIL = json_build_object('run_id', p_run_id, 'address', p_address, 'attempt', p_attempt)::text;
  END IF;
  IF v_a.settled_at IS NOT NULL THEN
    RETURN false;
  END IF;
  IF EXISTS (SELECT 1 FROM jsonb_array_elements(v_a.conditions) AS e
              WHERE (e->>'session')::integer IS NOT DISTINCT FROM p_session
                AND e->>'wait_id' = p_wait_id AND e->>'condition' = p_condition) THEN
    RETURN false;
  END IF;
  UPDATE mission_control.unit_attempt
     SET conditions = conditions || jsonb_build_array(jsonb_build_object(
           'session', p_session, 'wait_id', p_wait_id, 'condition', p_condition, 'at', now()))
   WHERE run_id = p_run_id AND address = p_address AND attempt = p_attempt;
  PERFORM mission_control.budget_wait_condition(p_run_id,p_address,p_attempt,p_session,p_wait_id,p_condition);
  RETURN true;
END
$$;
