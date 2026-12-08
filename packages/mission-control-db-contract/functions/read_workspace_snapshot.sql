-- 13 transfer: a decider can seal the collected snapshot of one exact producer attempt.
-- Returns the source session and content hash without granting access to the session log.
CREATE FUNCTION mission_control.read_workspace_snapshot(p_run_id uuid, p_address text, p_attempt integer)
RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
  SELECT jsonb_build_object('session',e.session,'snapshot_hash',e.body_hash)
  FROM mission_control.entry e
  WHERE e.tenant_id=mission_control.current_tenant() AND e.run_id=p_run_id
    AND e.unit_address=p_address AND e.attempt=p_attempt AND e.sub=''
    AND e.kind='workspace_snapshot' AND e.state='closed' AND e.body_hash IS NOT NULL
  ORDER BY e.position DESC LIMIT 1
$$;
