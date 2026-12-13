-- Explicit fresh attempt after a sealed, local-only failure. No repeat of effects or edits.
CREATE FUNCTION mission_control.request_agent_retry(p_run uuid,p_address text,p_attempt integer,p_position bigint,p_actor uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE t_ uuid:=current_tenant(); pos_ bigint; receipt_ jsonb; prior_ unit_attempt%ROWTYPE;
        eligible_ boolean; hold_ uuid;
BEGIN
 PERFORM pg_advisory_xact_lock(hashtextextended('scopes:' || p_run,0));
 PERFORM pg_advisory_xact_lock(hashtextextended('tick:' || p_run || ':',0));
 PERFORM 1 FROM principal p JOIN run r ON r.sponsor_id=p.id AND r.tenant_id=p.tenant_id
    WHERE p.id=p_actor AND p.kind='person' AND p.tenant_id=t_ AND r.id=p_run
      AND p.revoked_at IS NULL AND (p.expires_at IS NULL OR p.expires_at>now()) FOR SHARE OF p;
 IF NOT FOUND THEN RETURN NULL; END IF;
 SELECT position INTO pos_ FROM run WHERE id=p_run AND tenant_id=t_ AND sponsor_id=p_actor FOR UPDATE;
 IF NOT FOUND THEN RETURN NULL; END IF;
 SELECT j.body->'ids'||jsonb_build_object('position',j.position) INTO receipt_
    FROM run_journal j WHERE j.run_id=p_run AND j.tenant_id=t_ AND j.event_type='agent.retry_requested'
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
 IF EXISTS(SELECT 1 FROM run_control_fence f WHERE f.run_id=p_run AND f.cleared IS NULL
             AND (f.prefix='' OR p_address=f.prefix OR starts_with(p_address,f.prefix||'/')))
    OR EXISTS(SELECT 1 FROM run_prefix_stop s WHERE s.run_id=p_run
             AND (s.prefix='' OR p_address=s.prefix OR starts_with(p_address,s.prefix||'/')))
    THEN RETURN NULL; END IF;

 SELECT a.* INTO prior_ FROM unit u
 JOIN unit_attempt a ON (a.run_id,a.address,a.attempt,a.tenant_id)=(u.run_id,u.address,u.attempt,u.tenant_id)
 WHERE u.run_id=p_run AND u.address=p_address AND u.tenant_id=t_ AND u.attempt=p_attempt
    AND u.kind='agent' AND u.scope='' AND u.parent='' AND u.status='waiting'
    AND u.wait_reason='person' AND u.wait_detail='fault' AND a.settlement='fault'
    AND a.decided_at IS NOT NULL AND a.configuration_hash=u.configuration_hash
    AND a.saved_result->'outputs'='[]'::jsonb AND a.plan->>'context_version' IS NOT NULL
    AND a.plan->'verified_delivery'='true'::jsonb AND jsonb_array_length(a.sessions)=1
    AND jsonb_typeof(a.plan->'entries')='array'
 FOR UPDATE OF u;
 IF NOT FOUND THEN RETURN NULL; END IF;

 -- Only immutable launch inputs. A new resolution must never follow a moving head.
 IF EXISTS (SELECT 1 FROM jsonb_array_elements(prior_.plan->'entries') AS binding
    WHERE binding->>'form' IS DISTINCT FROM 'from'
       OR jsonb_array_length(binding->'sources') IS DISTINCT FROM 1
       OR (binding#>'{sources,0,unit}') IS DISTINCT FROM 'null'::jsonb
       OR NOT starts_with(COALESCE(binding#>>'{sources,0,binding_source}',''),'inputs.')
       OR binding#>>'{sources,0,hash}' IS NULL) THEN RETURN NULL; END IF;

 IF EXISTS (SELECT 1 FROM output_revision o WHERE o.run_id=p_run AND o.address=p_address)
    OR EXISTS (SELECT 1 FROM submit_outcome o WHERE o.run_id=p_run AND o.address=p_address AND o.revision_id IS NOT NULL)
    OR EXISTS (SELECT 1 FROM stage_request q WHERE q.run_id=p_run AND q.address=p_address
               AND q.request_kind<>'terminal_hold')
    OR EXISTS (SELECT 1 FROM addressed_command c WHERE c.run_id=p_run AND c.address=p_address
                 AND c.attempt=p_attempt AND c.disposition IN ('accepted','applied'))
    OR EXISTS (SELECT 1 FROM steering_file f WHERE f.run_id=p_run AND f.address=p_address AND f.attempt=p_attempt)
    THEN RETURN NULL; END IF;

 -- Only the sponsor's own unresolved fault decision can be superseded. Never
 -- answer it on their behalf. A competing final failure holds the same tick lock.
 SELECT q.request_ref INTO hold_ FROM stage_request q WHERE q.run_id=p_run AND q.address=p_address
    AND q.tenant_id=t_ AND q.attempt=p_attempt AND q.reviewer=p_actor AND q.version=1
    AND q.request_kind='terminal_hold' AND q.answer_ref IS NULL AND q.choices='["final_fail"]'::jsonb
 FOR UPDATE;
 IF NOT FOUND THEN RETURN NULL; END IF;

 -- A closed, gap-free provider session with no children or external tool calls.
 SELECT bool_or(kind='session_started' AND state='closed' AND facts->>'provider'='provider:deep_agents'
                AND facts#>>'{sandbox,network}'='locked')
    AND bool_or(kind='session_ended' AND state='closed' AND facts->>'settlement'='fault'
                AND facts->'complete'='true'::jsonb AND facts->'gap_count'='0'::jsonb)
    AND bool_or(kind='fault' AND state='closed')
    AND bool_and(session=1 AND sub='' AND kind IN
        ('session_started','session_ended','fault','point','plan_delivered','message','model_call',
         'tool_call','input_opened','output_refused')
        AND (kind<>'tool_call' OR COALESCE(facts->>'tool','') IN ('read_file','open_reference','submit_output')))
 INTO eligible_ FROM entry WHERE tenant_id=t_ AND run_id=p_run AND unit_address=p_address AND attempt=p_attempt;
 IF eligible_ IS NOT TRUE THEN RETURN NULL; END IF;

 receipt_:=jsonb_build_object('run_id',p_run,'scope','','address',p_address,'attempt',p_attempt,
    'next_attempt',p_attempt+1,'prior_plan_hash',prior_.plan_hash,'configuration_hash',prior_.configuration_hash,
    'observed',p_position,'person',p_actor,'superseded_request',hold_);
 UPDATE unit SET status='ready',wait_reason=NULL,wait_detail=NULL,ready_at=now(),updated_at=now()
     WHERE run_id=p_run AND address=p_address AND attempt=p_attempt;
 PERFORM append_event(p_run,'','agent.retry_requested',p_address,p_attempt,receipt_);
 pos_:=take_positions(p_run,1);
 UPDATE run_journal SET position=pos_ WHERE run_id=p_run AND tx=txid_current() AND position IS NULL;
 UPDATE run_head SET position=pos_,hint=true,hint_set_at=now() WHERE run_id=p_run AND scope='';
 RETURN receipt_||jsonb_build_object('position',pos_);
END $$;
