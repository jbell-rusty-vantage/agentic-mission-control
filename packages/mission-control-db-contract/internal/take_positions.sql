-- 05-engine, section 8, Function `take_positions(p_run_id uuid, p_count integer) -> bigint`: the run's one
-- counter of positions. Takes p_count positions and returns the first; it locks the run's row.
CREATE FUNCTION mission_control.take_positions(p_run_id uuid, p_count integer) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_first bigint;
BEGIN
  UPDATE mission_control.run SET position = position + p_count WHERE id = p_run_id
  RETURNING position - p_count + 1 INTO v_first;
  RETURN v_first;
END
$$;
