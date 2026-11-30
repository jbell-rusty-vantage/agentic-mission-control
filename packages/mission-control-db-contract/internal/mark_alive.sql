-- 05-engine, section 8, Function `mark_alive(p_run_id uuid, p_address text, p_attempt integer,
-- p_first_model_call boolean) -> boolean`: the alive mark, which 07's `append_entries` writes for every batch
-- of entries. Locks that one attempt's row alone; a settled attempt writes nothing and returns false.
CREATE FUNCTION mission_control.mark_alive(p_run_id uuid, p_address text, p_attempt integer,
                                           p_first_model_call boolean) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  UPDATE mission_control.unit_attempt
     SET alive_at = now(),
         first_model_call_at = CASE WHEN p_first_model_call AND first_model_call_at IS NULL THEN now()
                                    ELSE first_model_call_at END
   WHERE run_id = p_run_id AND address = p_address AND attempt = p_attempt AND settled_at IS NULL;
  IF FOUND THEN
    RETURN true;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM mission_control.unit_attempt
                  WHERE run_id = p_run_id AND address = p_address AND attempt = p_attempt) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC506', MESSAGE = 'UNIT_UNKNOWN',
      DETAIL = json_build_object('run_id', p_run_id, 'address', p_address, 'attempt', p_attempt)::text;
  END IF;
  RETURN false;
END
$$;
