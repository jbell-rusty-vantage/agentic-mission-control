-- 05-engine, section 8, Function `complete_run(p_run_id uuid, p_result text, p_accepted boolean) -> void`:
-- the run's end. Moves an `active` run to `ended` and writes the event `run.ended` through 07's append_event.
CREATE FUNCTION mission_control.complete_run(p_run_id uuid, p_result text, p_accepted boolean) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  UPDATE mission_control.run
     SET status = 'ended', result = p_result, accepted = p_accepted, ended_at = now()
   WHERE id = p_run_id AND status = 'active';
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'MC502', MESSAGE = 'RUN_NOT_ACTIVE',
      DETAIL = json_build_object('run_id', p_run_id)::text;
  END IF;
  PERFORM mission_control.append_event(p_run_id, '', 'run.ended', '', 0,
                                       jsonb_build_object('result', p_result, 'accepted', p_accepted));
END
$$;
