-- The intent is fenced before any supplier can receive its key. A confirmed key reopens its reply.
CREATE FUNCTION mission_control.effect_intent(p_run uuid,p_address text,p_attempt integer,p_target text,p_digest text,p_plan text,
 p_key uuid,p_confirm jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE t_ uuid:=current_tenant(); origin_ uuid; row_ effect_invocation%ROWTYPE; pos_ bigint;
        created_ boolean:=false; event_ boolean:=false; probe_ jsonb;
BEGIN
 -- Parallel effects can hold the same control fence. A stop, pause, or scheduling
 -- decision takes it exclusively. Do not upgrade a run SHARE lock when advancing
 -- its position: two siblings would wait on one another after the supplier call.
 PERFORM pg_advisory_xact_lock_shared(hashtextextended('scopes:' || p_run,0));
 PERFORM 1 FROM run WHERE id=p_run AND tenant_id=t_ FOR KEY SHARE;
 IF NOT FOUND OR EXISTS(SELECT 1 FROM run_journal j WHERE j.run_id=p_run AND j.tenant_id=t_
     AND j.event_type='run.stop_requested') THEN RETURN jsonb_build_object('state','stale'); END IF;
 PERFORM 1 FROM unit u JOIN unit_attempt a ON (a.run_id,a.address,a.attempt)=(u.run_id,u.address,u.attempt)
    JOIN run r ON r.id=u.run_id WHERE u.tenant_id=t_ AND u.run_id=p_run AND u.address=p_address AND u.attempt=p_attempt
      AND u.kind='effect' AND u.status='running' AND r.status='active' AND a.plan_hash=p_plan AND a.settled_at IS NULL
    FOR SHARE OF u,a;
 IF NOT FOUND THEN RETURN jsonb_build_object('state','stale'); END IF;
 -- This order is shared with the selection transaction. Only the selected ancestor can mint a new key.
 PERFORM 1 FROM fork_group g WHERE g.tenant_id=t_ AND g.id IN (WITH RECURSIVE ancestors(r) AS (
    SELECT p_run UNION ALL SELECT p.source_run FROM ancestors a JOIN fork_line l ON l.run_id=a.r JOIN fork_group p ON p.id=l.group_id
 ) SELECT l.group_id FROM ancestors a JOIN fork_line l ON l.run_id=a.r UNION SELECT id FROM fork_group WHERE source_run=p_run)
 ORDER BY g.id FOR SHARE;
 IF NOT selected_effect_line(p_run) THEN RETURN jsonb_build_object('state','not_chosen_line');END IF;
 WITH RECURSIVE ancestors(r) AS(SELECT p_run UNION ALL SELECT g.source_run FROM ancestors a JOIN fork_line l ON l.run_id=a.r
  JOIN fork_group g ON g.id=l.group_id) SELECT r INTO STRICT origin_ FROM ancestors a WHERE NOT EXISTS(SELECT FROM fork_line l WHERE l.run_id=a.r);
 -- A person-requested observation gets a new unit attempt, never a new supplier intent.
 SELECT j.body->'ids' INTO probe_ FROM run_journal j WHERE j.run_id=p_run AND j.tenant_id=t_
    AND j.event_type='effect.probe_requested' AND j.body->>'address'=p_address
    AND j.body->'ids'->>'probe_attempt'=p_attempt::text;
 IF p_key IS NULL AND probe_ IS NULL THEN
  INSERT INTO effect_invocation(tenant_id,origin,address,run_id,attempt,target,input_hash,plan_hash)
    VALUES(t_,origin_,p_address,p_run,p_attempt,p_target,p_digest,p_plan) ON CONFLICT DO NOTHING;
  created_:=FOUND;
 END IF;
 SELECT * INTO row_ FROM effect_invocation WHERE tenant_id=t_ AND origin=origin_ AND address=p_address AND target=p_target FOR UPDATE;
 IF NOT FOUND OR (row_.run_id,row_.input_hash) IS DISTINCT FROM (p_run,p_digest)
    OR (p_key IS NOT NULL AND row_.key<>p_key) THEN RETURN jsonb_build_object('state','conflict'); END IF;
 IF probe_ IS NULL THEN
    IF (row_.attempt,row_.plan_hash) IS DISTINCT FROM (p_attempt,p_plan) THEN
       RETURN jsonb_build_object('state','conflict'); END IF;
 ELSIF NOT (probe_ @> jsonb_build_object('key',row_.key,'original_attempt',row_.attempt,
     'target',p_target,'input_hash',p_digest,'plan_hash',row_.plan_hash))
     OR (p_confirm IS NOT NULL AND p_confirm->>'observed_via' IS DISTINCT FROM 'probe')
     OR NOT EXISTS (SELECT 1 FROM unit_attempt a JOIN unit_attempt prior
         ON (prior.run_id,prior.address,prior.attempt)=(p_run,p_address,row_.attempt)
         WHERE a.run_id=p_run AND a.address=p_address AND a.attempt=p_attempt
         AND prior.plan_hash=row_.plan_hash AND prior.configuration_hash=a.configuration_hash
         AND (prior.plan-'attempt'-'hash')=(a.plan-'attempt'-'hash')) THEN
    RETURN jsonb_build_object('state','conflict');
 END IF;
 IF created_ THEN
  PERFORM append_event(p_run,'','effect.prepared',p_address,p_attempt,
     jsonb_build_object('target',p_target,'input_hash',p_digest,'key',row_.key,'plan_hash',p_plan));
  event_:=true;
 ELSIF p_key IS NOT NULL AND p_confirm IS NOT NULL AND row_.confirmed IS NULL THEN
  IF p_confirm->>'key' IS DISTINCT FROM row_.key::text OR p_confirm->>'input_hash' IS DISTINCT FROM p_digest
     OR p_confirm->>'state' IS DISTINCT FROM 'confirmed' THEN RETURN jsonb_build_object('state','unconfirmed'); END IF;
  UPDATE effect_invocation SET confirmed=p_confirm WHERE key=p_key;
  PERFORM append_event(p_run,'','effect.confirmed',p_address,p_attempt,p_confirm||jsonb_build_object('target',p_target));
  row_.confirmed:=p_confirm;
  event_:=true;
 END IF;
 IF event_ THEN
  pos_:=take_positions(p_run,1);
  UPDATE run_journal SET position=pos_ WHERE run_id=p_run AND tx=txid_current() AND position IS NULL;
  UPDATE run_head SET position=pos_ WHERE run_id=p_run AND scope='';
 END IF;
 RETURN jsonb_build_object('state',CASE WHEN row_.confirmed IS NOT NULL THEN 'confirmed'
    WHEN created_ THEN 'dispatch' WHEN p_key IS NOT NULL THEN 'fenced' ELSE 'reconcile' END,
     'key',row_.key,'confirmation',row_.confirmed);
END $$;
