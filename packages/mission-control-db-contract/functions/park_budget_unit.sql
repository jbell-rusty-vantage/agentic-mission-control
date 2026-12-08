CREATE FUNCTION mission_control.park_budget_unit(p_run_id uuid,p_address text,p_attempt integer,p_session integer,p_wait_id text,p_snapshot text)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('scopes:'||p_run_id,0));
  PERFORM mission_control.use_blob(mission_control.current_tenant(),p_snapshot,'budget_workspace',
      p_run_id||'/'||p_address||'/'||p_attempt||'/'||p_session||'/'||p_wait_id);
  INSERT INTO mission_control.budget_workspace VALUES(mission_control.current_tenant(),p_run_id,p_address,
    p_attempt,p_session,p_wait_id,p_snapshot) ON CONFLICT DO NOTHING;
  IF NOT EXISTS(SELECT 1 FROM mission_control.budget_workspace WHERE run_id=p_run_id AND address=p_address
     AND attempt=p_attempt AND session=p_session AND wait_id=p_wait_id AND snapshot_hash=p_snapshot) THEN
     RAISE EXCEPTION USING ERRCODE='MC599',MESSAGE='budget_workspace_changed'; END IF;
  RETURN mission_control.record_unit_condition(p_run_id,p_address,p_attempt,p_session,p_wait_id,'paused');
END $$;
