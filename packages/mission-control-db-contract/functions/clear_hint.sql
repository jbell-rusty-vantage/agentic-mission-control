-- 05-engine, section 8, Function `clear_hint(p_run_id uuid, p_scope text) -> void`: the tick's first call,
-- a short transaction of its own: clears the scope's hint flag. One statement; a missing head updates nothing.
CREATE FUNCTION mission_control.clear_hint(p_run_id uuid, p_scope text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  UPDATE mission_control.run_head SET hint = false, hint_cleared_at = now()
   WHERE run_id = p_run_id AND scope = p_scope;
END
$$;
