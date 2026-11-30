-- 05-engine, section 8, Function `record_alive(p_run_id uuid, p_address text, p_attempt integer) -> boolean`:
-- the alive mark of 06's drive activity on every second heartbeat: `mark_alive` without the first model call.
CREATE FUNCTION mission_control.record_alive(p_run_id uuid, p_address text, p_attempt integer) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  RETURN mission_control.mark_alive(p_run_id, p_address, p_attempt, false);
END
$$;
