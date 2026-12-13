-- Only the page session and the exact verified act can operate this workspace.
CREATE FUNCTION mission_control.sandbox_transfer(p_mode text,p_actor uuid,p_operation text,p_steer_operation text,p_act uuid,p_fields jsonb,p_observed jsonb)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE t jsonb:=p_fields->'target'; r uuid:=(t->>'run_id')::uuid; addr text:=t->>'address';
 att integer:=(t->>'attempt')::integer; gen integer:=(t->>'generation')::integer;
 wk uuid:=(p_fields->>'sandbox')::uuid; epoch integer:=(p_fields->>'expected_epoch')::integer;
 h sandbox_handoff%ROWTYPE; f run_control_fence%ROWTYPE; live boolean; result jsonb; pos bigint; args jsonb;
BEGIN
 IF NOT steering_authorized(r,p_actor,p_steer_operation) THEN RETURN '{"state":"unavailable"}'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('scopes:'||r,0));
 SELECT * INTO h FROM sandbox_handoff WHERE tenant_id=current_tenant() AND sandbox=wk AND run_id=r AND address=addr
   AND attempt=att AND generation=gen ORDER BY begin_position DESC LIMIT 1 FOR UPDATE;
 IF p_mode IN ('inspect','notebook') THEN
   IF p_mode='inspect' AND h.id IS NULL THEN RETURN '{"state":"agent_in_control"}'; END IF;
   IF h.actor IS DISTINCT FROM p_actor OR (p_mode='notebook' AND (h.phase<>'held_by_person'
     OR h.id::text<>p_fields->>'handoff' OR h.initial_epoch+1<>epoch OR EXISTS
        (SELECT 1 FROM run WHERE id=r AND status NOT IN ('active','paused')) OR EXISTS
        (SELECT 1 FROM run_journal WHERE run_id=r AND event_type='run.stop_requested'))) THEN RETURN '{"state":"MCF06"}'; END IF;
 ELSE
   IF NOT EXISTS(SELECT 1 FROM person_page_act a WHERE a.tenant_id=current_tenant() AND a.id=p_act AND a.person=p_actor
      AND a.passkey IS NOT NULL AND a.fields=p_fields
      AND a.operation=p_operation)
   THEN RETURN '{"state":"unavailable"}'; END IF;
   SELECT EXISTS(SELECT 1 FROM unit_attempt a JOIN run ON run.id=a.run_id WHERE a.run_id=r AND a.address=addr
     AND a.attempt=att AND a.settled_at IS NULL AND (a.sessions->-1->>'session')::integer=gen AND run.status IN ('active','paused')
     AND NOT EXISTS(SELECT 1 FROM run_journal WHERE run_id=r AND event_type='run.stop_requested')) INTO live;
   IF p_mode='begin' AND (h.id IS NULL OR h.phase='agent_in_control' AND h.id<>p_act) THEN
     SELECT * INTO f FROM run_control_fence WHERE run_id=r AND pause_ref=p_fields->>'pause_ref' AND cleared IS NULL
       AND (prefix='' OR prefix=addr OR left(addr,length(prefix)+1)=prefix||'/');
     IF NOT live OR f.pause_ref IS NULL OR epoch<>(p_observed->>'epoch')::integer OR NOT EXISTS (
       SELECT 1 FROM unit_attempt WHERE run_id=r AND address=addr AND attempt=att
       AND conditions->-1->>'condition'='paused' AND (conditions->-1->>'session')::integer=gen)
     THEN RETURN '{"state":"MCF06"}'; END IF;
     pos:=command_event(r,addr,att,'takeover.revoking_agent',jsonb_build_object('handoff',p_act,'epoch',epoch,'pause',f.applied));
     INSERT INTO sandbox_handoff(tenant_id,id,run_id,address,attempt,generation,sandbox,actor,pause_ref,pause_prefix,
        initial_epoch,phase,begin_position,before_hash) VALUES(current_tenant(),p_act,r,addr,att,gen,wk,p_actor,
        f.pause_ref,f.prefix,epoch,'revoking_agent',pos,p_observed->>'workspace_hash') RETURNING * INTO h;
   ELSIF p_mode IN ('begin','held') THEN
     IF h.id IS DISTINCT FROM p_act OR h.actor<>p_actor THEN RETURN '{"state":"MCF06"}'; END IF;
     IF p_mode='held' AND h.phase='revoking_agent' AND live THEN
        PERFORM command_event(r,addr,att,'takeover.held',jsonb_build_object('handoff',h.id,'epoch',epoch+1));
        UPDATE sandbox_handoff SET phase='held_by_person' WHERE id=h.id RETURNING * INTO h;
     END IF;
   ELSE
     IF h.id IS NULL OR h.id::text<>p_fields->>'handoff' OR h.actor<>p_actor OR h.initial_epoch+1<>epoch
        OR h.return_act IS NOT NULL AND h.return_act<>p_act THEN RETURN '{"state":"MCF06"}'; END IF;
     IF p_mode='return' AND h.phase='held_by_person' AND live THEN
        UPDATE sandbox_handoff SET phase='revoking_person',return_act=p_act,file_name=p_fields->>'filename',
          file_hash=p_fields->>'digest' WHERE id=h.id RETURNING * INTO h;
     ELSIF p_mode='attach' AND h.phase='revoking_person' AND live THEN
       IF NOT EXISTS(SELECT 1 FROM blob WHERE tenant_id=current_tenant() AND hash=h.file_hash AND state='present') THEN RETURN '{"state":"unavailable"}'; END IF;
       args:=jsonb_build_object('attachments',jsonb_build_array(jsonb_build_object('ref',h.file_name,'hash',h.file_hash,'purpose','source')));
       pos:=command_event(r,addr,att,'command.accepted',jsonb_build_object('kind','add_context','actor',p_actor,'handoff',h.id,'digest',p_observed->>'command_hash'));
       INSERT INTO addressed_command(tenant_id,run_id,address,attempt,generation,actor,request_id,kind,payload,digest,received,disposition,operation)
        VALUES(current_tenant(),r,addr,att,gen,p_actor,h.addition_id::text,'add_context',args,p_observed->>'command_hash',pos,'accepted',p_steer_operation);
       UPDATE sandbox_handoff SET phase='attaching_return',after_hash=p_observed->>'workspace_hash',addition_position=pos WHERE id=h.id RETURNING * INTO h;
     ELSIF p_mode='resume' AND h.phase='attaching_return' THEN
       IF NOT live THEN RETURN '{"state":"MCF06"}'; END IF;
       result:=apply_control_command(r,h.pause_prefix,0,1,p_actor,p_steer_operation,'resume:'||h.id,'resume',
          jsonb_build_object('pause_ref',h.pause_ref),p_observed->>'resume_hash');
       IF result->>'state'<>'applied' THEN RETURN '{"state":"MCF06"}'; END IF;
       UPDATE sandbox_handoff SET resume_position=(result->>'applied')::bigint WHERE id=h.id RETURNING * INTO h;
       IF EXISTS (SELECT 1 FROM run_control_fence WHERE run_id=r AND cleared IS NULL AND (prefix='' OR prefix=addr OR left(addr,length(prefix)+1)=prefix||'/')) THEN
          RETURN jsonb_build_object('state','other_pause','addition_id',h.addition_id,'resume_position',h.resume_position);
       END IF;
     ELSIF p_mode IN ('admitted','finish') AND h.phase='attaching_return' AND h.resume_position IS NOT NULL THEN
       IF NOT live OR EXISTS(SELECT 1 FROM run_control_fence remaining WHERE remaining.run_id=r AND remaining.cleared IS NULL
         AND (remaining.prefix='' OR remaining.prefix=addr OR starts_with(addr,remaining.prefix||'/'))) THEN
         RETURN '{"state":"MCF06"}'; END IF;
       SELECT jsonb_build_object('released',a.conditions->-1,'unit_status',u.status,'tick',d.tick_id,'loaded_position',d.loaded_position)
         INTO result FROM unit_attempt a JOIN unit u USING(run_id,address)
         JOIN LATERAL (SELECT tick_id,loaded_position FROM tick_record j WHERE j.run_id=r AND j.scope=u.scope
           AND j.loaded_position>=h.resume_position ORDER BY j.started_at DESC LIMIT 1) d ON true
         WHERE a.run_id=r AND a.address=addr AND a.attempt=att AND u.attempt=att
           AND a.conditions->-1->>'condition'='resumed' AND (a.conditions->-1->>'session')::integer=gen;
       IF result IS NULL THEN RETURN '{"state":"pending_admission"}'; END IF;
       IF p_mode='admitted' THEN RETURN jsonb_build_object('state','admitted','admission',result); END IF;
       pos:=command_event(r,addr,att,'takeover.returned',jsonb_build_object('handoff',h.id,'resume',h.resume_position,'addition',h.addition_id,'admission',result));
       UPDATE sandbox_handoff SET phase='agent_in_control',end_position=pos WHERE id=h.id RETURNING * INTO h;
     END IF;
   END IF;
 END IF;
 RETURN jsonb_build_object('state',h.phase,'handoff',h.id,'sandbox',wk,'actor',h.actor,'pause_ref',h.pause_ref,'initial_epoch',h.initial_epoch,
    'before_hash',h.before_hash,'after_hash',h.after_hash,'begin_position',h.begin_position,'end_position',h.end_position,
    'addition_id',h.addition_id,'addition_position',h.addition_position,'resume_position',h.resume_position);
END $$;
