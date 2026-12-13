-- A sponsor can ask for another observation. Dispatch remains bound to the original attempt.
CREATE FUNCTION mission_control.request_effect_probe(p_run uuid,p_address text,p_attempt integer,p_position bigint,p_actor uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE t_ uuid:=current_tenant(); pos_ bigint; receipt_ jsonb; prior_ effect_invocation%ROWTYPE;
BEGIN
 PERFORM pg_advisory_xact_lock(hashtextextended('scopes:' || p_run,0));
 PERFORM 1 FROM principal p JOIN run r ON r.sponsor_id=p.id AND r.tenant_id=p.tenant_id
    WHERE p.id=p_actor AND p.kind='person' AND p.tenant_id=t_ AND r.id=p_run
      AND p.revoked_at IS NULL AND (p.expires_at IS NULL OR p.expires_at>now()) FOR SHARE OF p;
 IF NOT FOUND THEN RETURN NULL; END IF;
 SELECT position INTO pos_ FROM run WHERE id=p_run AND tenant_id=t_ AND sponsor_id=p_actor FOR UPDATE;
 IF NOT FOUND THEN RETURN NULL; END IF;
 SELECT j.body->'ids'||jsonb_build_object('position',j.position) INTO receipt_
    FROM run_journal j WHERE j.run_id=p_run AND j.tenant_id=t_ AND j.event_type='effect.probe_requested'
      AND j.body->>'address'=p_address AND (j.body->>'attempt')::integer=p_attempt
      AND (j.body->'ids'->>'observed')::bigint=p_position AND j.body->'ids'->>'person'=p_actor::text;
 IF FOUND THEN RETURN receipt_; END IF;
 IF p_position IS NULL OR pos_<>p_position OR p_attempt IS NULL OR p_attempt NOT BETWEEN 1 AND 2147483646
    OR NOT EXISTS(SELECT 1 FROM run WHERE id=p_run AND status='active')
    OR EXISTS(SELECT 1 FROM run_journal j WHERE j.run_id=p_run AND j.tenant_id=t_
              AND j.event_type='run.stop_requested') THEN RETURN NULL; END IF;
 PERFORM 1 FROM fork_group g WHERE g.tenant_id=t_ AND g.id IN (WITH RECURSIVE ancestors(r) AS (
    SELECT p_run UNION ALL SELECT p.source_run FROM ancestors a JOIN fork_line l ON l.run_id=a.r JOIN fork_group p ON p.id=l.group_id
 ) SELECT l.group_id FROM ancestors a JOIN fork_line l ON l.run_id=a.r UNION SELECT id FROM fork_group WHERE source_run=p_run)
 ORDER BY g.id FOR SHARE;
 IF NOT selected_effect_line(p_run) THEN RETURN NULL; END IF;
 SELECT e.* INTO prior_ FROM unit u
 JOIN unit_attempt a ON (a.run_id,a.address,a.attempt)=(u.run_id,u.address,u.attempt)
 JOIN effect_invocation e ON (e.run_id,e.address,e.tenant_id)=(u.run_id,u.address,u.tenant_id)
 JOIN unit_attempt original ON (original.run_id,original.address,original.attempt)=(e.run_id,e.address,e.attempt)
 JOIN catalog_item c ON c.tenant_id=t_ AND c.ref=e.target AND c.kind='effect'
 WHERE u.run_id=p_run AND u.address=p_address AND u.tenant_id=t_ AND u.attempt=p_attempt
    AND u.kind='effect' AND u.status='waiting' AND u.wait_reason='person' AND u.wait_detail='uncertain'
    AND u.scope='' AND u.parent='' AND a.settlement='uncertain' AND a.decided_at IS NOT NULL
    AND original.plan_hash=e.plan_hash AND original.configuration_hash=u.configuration_hash
    AND a.configuration_hash=u.configuration_hash AND e.confirmed IS NULL
    AND e.attempt<=p_attempt AND (c.document::jsonb->'body'->'status_probe')='true'::jsonb
    AND (original.plan-'attempt'-'hash')=(a.plan-'attempt'-'hash')
 FOR UPDATE OF u,e;
 IF NOT FOUND THEN RETURN NULL; END IF;
 receipt_:=jsonb_build_object('run_id',p_run,'scope','','address',p_address,'attempt',p_attempt,
    'probe_attempt',p_attempt+1,'original_attempt',prior_.attempt,'key',prior_.key,
    'target',prior_.target,'input_hash',prior_.input_hash,'plan_hash',prior_.plan_hash,
    'observed',p_position,'person',p_actor);
 UPDATE unit SET status='ready',wait_reason=NULL,wait_detail=NULL,ready_at=now(),updated_at=now()
     WHERE run_id=p_run AND address=p_address AND attempt=p_attempt;
 PERFORM append_event(p_run,'','effect.probe_requested',p_address,p_attempt,receipt_);
 pos_:=take_positions(p_run,1);
 UPDATE run_journal SET position=pos_ WHERE run_id=p_run AND tx=txid_current() AND position IS NULL;
 UPDATE run_head SET position=pos_,hint=true,hint_set_at=now() WHERE run_id=p_run AND scope='';
 RETURN receipt_||jsonb_build_object('position',pos_);
END $$;
