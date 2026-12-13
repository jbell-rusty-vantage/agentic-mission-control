-- Record the first authenticated stop at a new scope head; retries return its original receipt.
CREATE FUNCTION mission_control.request_run_stop(p_run_id uuid, p_actor uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE pos bigint; st text; owners jsonb;
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('scopes:' || p_run_id, 0));
  PERFORM 1 FROM mission_control.principal WHERE id=p_actor AND tenant_id=mission_control.current_tenant()
        AND kind='person' AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at>now());
  IF NOT FOUND THEN RETURN NULL; END IF;
  SELECT r.status INTO st FROM mission_control.run r WHERE r.id=p_run_id
      AND r.tenant_id=mission_control.current_tenant() FOR UPDATE;
  IF NOT FOUND THEN RETURN NULL; END IF;
  SELECT j.position INTO pos FROM mission_control.run_journal j
    WHERE j.run_id=p_run_id AND j.event_type='run.stop_requested' ORDER BY position LIMIT 1;
  IF pos IS NULL THEN
    IF st NOT IN ('active','paused') OR NOT EXISTS (
      SELECT 1 FROM mission_control.effective_run_configuration c
      WHERE c.run_id=p_run_id AND c.scheduler IN ('scheduler@3','scheduler@4')) THEN RETURN NULL; END IF;
    PERFORM mission_control.append_event(p_run_id,'','run.stop_requested','',0,jsonb_build_object('person',p_actor));
    pos:=mission_control.take_positions(p_run_id,1);
    UPDATE mission_control.run_journal SET position=pos WHERE run_id=p_run_id AND tx=txid_current() AND position IS NULL;
    UPDATE mission_control.run_head SET position=pos,hint=true,hint_set_at=now() WHERE run_id=p_run_id;
    UPDATE mission_control.addressed_command SET disposition='stopped',boundary='stop:'||pos
      WHERE run_id=p_run_id AND disposition='accepted';
    UPDATE mission_control.budget_waiter SET state=CASE WHEN expires_at<=statement_timestamp() THEN 'expired' ELSE 'stopped' END
      WHERE run_id=p_run_id AND state IN ('parked','released');
    PERFORM mission_control.close_subagent_sessions(p_run_id,NULL,NULL);
    -- Commit the callee stop before returning the person's receipt, including indefinite waits.
    WITH RECURSIVE children(id) AS (
      SELECT p_run_id
      UNION ALL SELECT r.id FROM mission_control.run r JOIN children parent ON r.parent_run_id=parent.id
    ), stopped AS (
      UPDATE mission_control.stage_call c SET cancel_requested=true
        WHERE c.run_id IN (SELECT id FROM children) AND NOT c.cancel_requested AND c.released_at IS NULL
        RETURNING c.callee_run_id
    )
    UPDATE mission_control.run_head SET hint=true,hint_set_at=now()
      WHERE run_id IN (SELECT callee_run_id FROM stopped);
  END IF;
  SELECT jsonb_agg(scope ORDER BY scope) INTO owners FROM mission_control.run_head WHERE run_id=p_run_id;
  RETURN jsonb_build_object('run_id',p_run_id,'position',pos,'scopes',owners);
END
$$;

