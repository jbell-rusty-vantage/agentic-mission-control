-- 14 §5.3: a direct authenticated person resolves a versioned choice belonging to that person.
CREATE FUNCTION mission_control.apply_request_answer(p_request_ref uuid, p_version integer, p_actor uuid, p_choice text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE q mission_control.stage_request%ROWTYPE; pos bigint; origin uuid; prefix text; active boolean;
  run_state text; terminal boolean; target jsonb := '{}'::jsonb;
BEGIN
  SELECT s.run_id,s.request_kind='terminal_hold',u.scope INTO origin,terminal,prefix
    FROM mission_control.stage_request s
    JOIN mission_control.unit u ON u.run_id=s.run_id AND u.address=s.address
    JOIN mission_control.principal p
    ON p.id=s.reviewer AND p.tenant_id=s.tenant_id AND p.kind='person'
   WHERE s.request_kind<>'budget' AND s.request_ref=p_request_ref AND s.reviewer=p_actor AND s.tenant_id=mission_control.current_tenant()
     AND p.revoked_at IS NULL AND (p.expires_at IS NULL OR p.expires_at>now());
  IF NOT FOUND THEN RETURN jsonb_build_object('state','unavailable'); END IF;
  IF terminal THEN
    PERFORM pg_advisory_xact_lock(hashtextextended('tick:'||origin||':'||prefix,0));
    PERFORM 1 FROM mission_control.run_head WHERE run_id=origin AND scope=prefix FOR UPDATE;
    target := jsonb_build_object('wake',jsonb_build_object('run_id',origin,'scope',prefix));
  END IF;
  SELECT status INTO run_state FROM mission_control.run WHERE id=origin FOR UPDATE;
  SELECT * INTO STRICT q FROM mission_control.stage_request WHERE request_ref=p_request_ref FOR UPDATE;
  IF p_version<>q.version OR NOT (q.choices ? p_choice) THEN RETURN jsonb_build_object('state','refused'); END IF;
  IF q.answer_ref IS NOT NULL THEN
    IF q.choice<>p_choice THEN RETURN jsonb_build_object('state','already_decided'); END IF;
    RETURN jsonb_build_object('state','answered','answer_ref',q.answer_ref,'position',q.position) || target;
  END IF;
  SELECT u.scope, u.attempt=q.attempt AND CASE WHEN q.request_kind='terminal_hold'
     THEN run_state IN ('active','paused') AND a.decided_at IS NOT NULL AND u.wait_reason='person'
          AND ((u.status='rejected' AND u.held) OR (u.status='waiting' AND u.wait_detail='fault'))
     ELSE u.status='running' AND a.settled_at IS NULL END INTO prefix,active
    FROM mission_control.unit u JOIN mission_control.unit_attempt a ON a.run_id=u.run_id AND a.address=u.address AND a.attempt=q.attempt
   WHERE u.run_id=q.run_id AND u.address=q.address FOR UPDATE OF u,a;
  IF active IS DISTINCT FROM true THEN RETURN jsonb_build_object('state','stale'); END IF;
  q.answer_ref := gen_random_uuid();
  IF q.request_kind='terminal_hold' THEN
    IF p_choice <> 'final_fail' THEN RETURN jsonb_build_object('state','refused'); END IF;
    UPDATE mission_control.unit SET status='failed', held=false, wait_reason=NULL, wait_detail=NULL,
      updated_at=now() WHERE run_id=q.run_id AND address=q.address AND attempt=q.attempt;
    PERFORM mission_control.append_event(q.run_id,prefix,'stage.failed',q.address,q.attempt,
      jsonb_build_object('request_ref',q.request_ref,'answer_ref',q.answer_ref,'actor',p_actor));
    pos := mission_control.take_positions(q.run_id,1);
    UPDATE mission_control.run_journal SET position=pos WHERE run_id=q.run_id AND tx=txid_current()
      AND position IS NULL AND event_type='stage.failed';
  END IF;
  PERFORM mission_control.append_event(q.run_id,prefix,'request.answered',q.address,q.attempt,
    jsonb_build_object('request_ref',q.request_ref,'answer_ref',q.answer_ref,'actor',p_actor,'basis','direct_person','version',q.version));
  pos := mission_control.take_positions(q.run_id,1);
  UPDATE mission_control.run_journal SET position=pos WHERE run_id=q.run_id AND tx=txid_current() AND position IS NULL AND event_type='request.answered';
  UPDATE mission_control.stage_request SET choice=p_choice, answered_by=p_actor, position=pos, answer_ref=q.answer_ref WHERE request_ref=q.request_ref;
  IF terminal THEN
    UPDATE mission_control.run_head SET position=pos,hint=true,hint_set_at=now()
      WHERE run_id=origin AND scope=prefix;
  END IF;
  RETURN jsonb_build_object('state','answered','answer_ref',q.answer_ref,'position',pos) || target;
END $$;
