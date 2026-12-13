-- Commit run-owned commands under the tick lock. The unit gate and scheduler read the same fences.
CREATE FUNCTION mission_control.apply_control_command(p_run_id uuid,p_address text,p_attempt integer,p_generation integer,p_actor uuid,p_operation text,p_request text,p_kind text,p_payload jsonb,p_digest text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE cmd mission_control.addressed_command%ROWTYPE; phase text; actor_kind text; pos bigint;
        stop_reply jsonb; child record; pause_key text; state text:='applied';
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('scopes:'||p_run_id,0));
  IF NOT (CASE WHEN p_kind='raise_budget' THEN mission_control.budget_authorized(p_run_id,p_actor,p_operation) ELSE mission_control.steering_authorized(p_run_id,p_actor,p_operation) END) THEN RETURN '{"state":"unavailable"}'; END IF;
  SELECT kind INTO actor_kind FROM mission_control.principal WHERE id=p_actor;
  IF actor_kind<>'person' AND p_kind IN ('stop','resume','raise_budget') THEN RETURN '{"state":"unavailable"}'; END IF;
  PERFORM pg_advisory_xact_lock(hashtextextended('command:'||p_actor||':'||p_request,0));
  SELECT * INTO cmd FROM mission_control.addressed_command WHERE actor=p_actor AND request_id=p_request AND tenant_id=mission_control.current_tenant();
  IF FOUND THEN
    IF cmd.digest<>p_digest THEN RETURN '{"state":"MCF01"}'; END IF;
  ELSE
    SELECT status INTO phase FROM mission_control.run WHERE id=p_run_id FOR UPDATE;
    IF p_attempt<>0 OR p_generation<>1 OR phase NOT IN ('active','paused') OR (
       p_address<>'' AND NOT EXISTS(SELECT 1 FROM mission_control.unit WHERE run_id=p_run_id AND address=p_address)) OR EXISTS(
       SELECT 1 FROM mission_control.run_journal WHERE run_id=p_run_id AND event_type='run.stop_requested') THEN state:='stale';
    ELSIF p_kind='pause' AND EXISTS(SELECT 1 FROM mission_control.run_control_fence WHERE run_id=p_run_id AND prefix=p_address AND cleared IS NULL) THEN state:='stale';
    ELSIF p_kind='resume' AND EXISTS(
      SELECT 1 FROM mission_control.sandbox_handoff h WHERE h.run_id=p_run_id
        AND h.pause_ref=p_payload->>'pause_ref' AND h.phase NOT IN ('agent_in_control','closed')
        AND NOT (h.phase='attaching_return' AND h.actor=p_actor AND p_request='resume:'||h.id::text)
    ) THEN state:='stale';
    ELSIF p_kind='resume' AND NOT EXISTS(SELECT 1 FROM mission_control.run_control_fence WHERE run_id=p_run_id AND prefix=p_address AND cleared IS NULL AND pause_ref=p_payload->>'pause_ref') THEN state:='stale';
    ELSIF EXISTS(SELECT 1 FROM mission_control.run_prefix_stop f WHERE f.run_id=p_run_id AND (p_address=f.prefix OR starts_with(p_address,f.prefix||'/'))) THEN state:='stale';
    ELSIF p_kind='raise_budget' THEN
      state:=mission_control.increase_run_money(p_run_id,p_actor,p_operation,p_payload);
      IF state='unavailable' THEN RETURN '{"state":"unavailable"}'; END IF;
    END IF;
    pos:=mission_control.command_event(p_run_id,p_address,0,CASE WHEN state='applied' THEN 'command.accepted' ELSE 'command.refused' END,
         jsonb_build_object('actor',p_actor,'request_id',p_request,'digest',p_digest,'kind',p_kind,'generation',p_generation));
    INSERT INTO mission_control.addressed_command(tenant_id,run_id,address,attempt,generation,actor,request_id,kind,payload,digest,received,disposition,operation)
       VALUES(mission_control.current_tenant(),p_run_id,p_address,0,p_generation,p_actor,p_request,p_kind,p_payload,p_digest,pos,state,p_operation) RETURNING * INTO cmd;
    IF state='applied' THEN
      IF p_kind='raise_budget' THEN
        PERFORM mission_control.release_budget_waiters(p_run_id,p_actor,p_request,p_payload->'waiters');
      ELSIF p_kind='stop' AND p_address<>'' THEN
        UPDATE mission_control.budget_waiter w SET state=CASE WHEN w.expires_at<=statement_timestamp() THEN 'expired' ELSE 'stopped' END
          WHERE w.run_id=p_run_id AND w.state IN ('parked','released') AND (address=p_address OR starts_with(address,p_address||'/'));
        INSERT INTO mission_control.run_prefix_stop VALUES(mission_control.current_tenant(),p_run_id,p_address,pos);
        UPDATE mission_control.addressed_command SET disposition='stopped',boundary='stop:'||pos
          WHERE run_id=p_run_id AND disposition='accepted' AND (address=p_address OR starts_with(address,p_address||'/'));
        FOR child IN SELECT DISTINCT s.parent,s.attempt FROM mission_control.subagent_session s WHERE s.run_id=p_run_id
          AND s.state<>'closed' AND (s.parent=p_address OR starts_with(s.parent,p_address||'/')) LOOP
          PERFORM mission_control.close_subagent_sessions(p_run_id,child.parent,child.attempt);
        END LOOP;
        WITH RECURSIVE children(id) AS (
          SELECT callee_run_id FROM mission_control.stage_call WHERE run_id=p_run_id
            AND (address=p_address OR starts_with(address,p_address||'/')) AND released_at IS NULL
          UNION ALL SELECT c.callee_run_id FROM mission_control.stage_call c JOIN children p ON c.run_id=p.id WHERE c.released_at IS NULL
        ), stopped AS (
          UPDATE mission_control.stage_call SET cancel_requested=true WHERE callee_run_id IN (SELECT id FROM children)
            AND NOT cancel_requested RETURNING callee_run_id
        ) UPDATE mission_control.run_head SET hint=true,hint_set_at=now() WHERE run_id IN (SELECT callee_run_id FROM stopped);
      ELSIF p_kind='stop' THEN
        stop_reply:=mission_control.request_run_stop(p_run_id,p_actor);
        IF stop_reply IS NULL THEN RAISE EXCEPTION 'stop owner refused active scoped command'; END IF;
      END IF;
      pos:=mission_control.command_event(p_run_id,p_address,0,'command.applied',jsonb_build_object('actor',p_actor,'request_id',p_request,'digest',p_digest,'kind',p_kind));
      IF p_kind='pause' THEN
        pause_key:=p_actor::text||':'||p_request;
        INSERT INTO mission_control.run_control_fence VALUES(mission_control.current_tenant(),p_run_id,p_address,pause_key,pos,NULL);
        IF p_address='' THEN UPDATE mission_control.run SET status='paused' WHERE id=p_run_id; END IF;
      ELSIF p_kind='resume' THEN
        UPDATE mission_control.run_control_fence SET cleared=pos WHERE run_id=p_run_id AND prefix=p_address AND pause_ref=p_payload->>'pause_ref' AND cleared IS NULL;
        IF p_address='' THEN UPDATE mission_control.run SET status='active' WHERE id=p_run_id; END IF;
      END IF;
      UPDATE mission_control.addressed_command SET seen=pos,applied=pos,boundary='run:'||pos WHERE actor=p_actor AND request_id=p_request RETURNING * INTO cmd;
      UPDATE mission_control.run_head SET position=pos,hint=true,hint_set_at=now() WHERE run_id=p_run_id;
    END IF;
  END IF;
  RETURN jsonb_build_object('state',CASE WHEN cmd.disposition='stale' THEN 'MCF02' ELSE cmd.disposition END,'kind',cmd.kind,
     'request_id',cmd.request_id,'actor',cmd.actor,'digest',cmd.digest,'received',cmd.received,'seen',cmd.seen,'applied',cmd.applied,'boundary',cmd.boundary,
     'scopes',(SELECT coalesce(jsonb_agg(h.scope ORDER BY h.scope),'[]'::jsonb) FROM mission_control.run_head h
           WHERE h.run_id=p_run_id AND (p_address='' OR h.scope='' OR h.scope=p_address OR starts_with(p_address,h.scope||'/') OR starts_with(h.scope,p_address||'/'))),
     'pause_ref',CASE WHEN cmd.kind='pause' AND cmd.disposition='applied' THEN cmd.actor::text||':'||cmd.request_id END,
     'target',jsonb_build_object('run_id',p_run_id,'address',cmd.address,'attempt',cmd.attempt,'generation',cmd.generation));
END
$$;
