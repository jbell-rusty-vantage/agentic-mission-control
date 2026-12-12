-- 14 §5. Signed page resolution, fenced by displayed packet, run and current producer head.
-- 15 §9.2 step 4: a person's pause on the checkpoint holds it. A signed accept or edit there is kept as the
-- reviewed snapshot a line can fork from, and the checkpoint opens its next round when the pause is resumed.
CREATE FUNCTION mission_control.resolve_checkpoint(p_run uuid,p_address text,p_round integer,p_actor uuid,p_operation text,
  p_request text,p_hash text,p_display text,p_act uuid,p_key uuid,p_action text,p_payload jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE
  r mission_control.run%ROWTYPE;
  holder mission_control.unit%ROWTYPE;
  old_ mission_control.checkpoint_resolution%ROWTYPE;
  display_ jsonb;
  entries_ jsonb;
  control_ jsonb;
  edited_ jsonb;
  cand_ review_edit_candidate%ROWTYPE;
  item_ jsonb;
  receipt_ jsonb;
  next_ integer;
  pos_ bigint;
  held_ boolean;
BEGIN
  SELECT * INTO r FROM mission_control.run WHERE tenant_id=mission_control.current_tenant() AND id=p_run FOR UPDATE;
  display_:=mission_control.review_packet_for(p_run,p_address,p_round,p_actor);
  IF display_ IS NULL OR NOT EXISTS(SELECT 1 FROM mission_control.person_page_act WHERE tenant_id=r.tenant_id AND id=p_act
    AND person=p_actor AND passkey=p_key AND operation=p_operation AND expires_at>now()
    AND fields @> jsonb_build_object('kind','checkpoint','task',p_run::text||'/'||p_address,'round',p_round,
      'decision_id',p_request,'packet_hash',p_display,'action',p_action,'payload',p_payload))
    THEN RETURN NULL; END IF;
  SELECT * INTO old_ FROM mission_control.checkpoint_resolution
    WHERE tenant_id=r.tenant_id AND actor=p_actor AND request_id=p_request;
  IF FOUND THEN
    IF old_.argument_hash=p_hash THEN RETURN old_.receipt; END IF;
    RETURN jsonb_build_object('state','conflict');
  END IF;
  SELECT * INTO holder FROM mission_control.unit WHERE run_id=p_run AND address=p_address FOR UPDATE;
  IF r.status<>'active' OR holder.status<>'waiting' OR holder.wait_detail<>'checkpoint_review'
    OR coalesce((holder.expansion->>'review_round')::integer,1)<>p_round
    OR display_->>'packet_hash' IS DISTINCT FROM p_display OR EXISTS(
      SELECT 1 FROM mission_control.checkpoint_resolution WHERE run_id=p_run AND address=p_address AND round=p_round)
    THEN RETURN jsonb_build_object('state','stale_display'); END IF;
  entries_:=display_#>'{packet,entries}';
  held_:=EXISTS(SELECT 1 FROM mission_control.run_control_fence f WHERE f.run_id=p_run AND f.cleared IS NULL
    AND f.prefix<>'' AND (p_address=f.prefix OR starts_with(p_address,f.prefix||'/')));
  IF EXISTS(SELECT 1 FROM jsonb_array_elements(entries_) v WHERE NOT EXISTS(
      SELECT 1 FROM mission_control.accepted_head h WHERE h.run_id=p_run AND h.address=v->>'address'
      AND h.output=v->>'output' AND h.hash=v->>'hash' AND h.attempt=(v->>'attempt')::integer
      AND (v->>'revision_id')::uuid=(
        SELECT history.revision_id FROM accepted_head_history history JOIN run_journal j
          ON j.run_id=history.run_id AND j.tx=history.decision_tx AND (j.kind='decision' OR j.event_type='output.edited')
        WHERE history.run_id=h.run_id AND history.address=h.address AND history.output=h.output
        ORDER BY j.position DESC LIMIT 1)))
    THEN RETURN jsonb_build_object('state','stale_head'); END IF;
  IF p_action='accept' THEN
    IF p_payload->'revisions' IS DISTINCT FROM (SELECT jsonb_agg(v->'revision_id') FROM jsonb_array_elements(entries_) v)
      THEN RETURN jsonb_build_object('state','wrong_subject'); END IF;
    IF NOT held_ THEN
      UPDATE mission_control.unit SET status='accepted',wait_reason=NULL,wait_detail=NULL,
        release_result='release',updated_at=now() WHERE run_id=p_run AND address=p_address;
    END IF;
  ELSIF p_action IN ('revise','redo') THEN
    SELECT v INTO item_ FROM jsonb_array_elements(entries_) v WHERE v->>'address'=p_payload->>'producer';
    IF item_ IS NULL OR (p_action='revise' AND item_->>'revision_id' IS DISTINCT FROM p_payload->>'revision')
      OR (p_action='redo' AND p_payload->>'initial_boundary' IS DISTINCT FROM item_->>'address'||'/attempt:'||(item_->>'attempt'))
      THEN RETURN jsonb_build_object('state','wrong_subject'); END IF;
    IF EXISTS(SELECT 1 FROM mission_control.unit_attempt a WHERE a.run_id=p_run
        AND EXISTS(SELECT 1 FROM jsonb_array_elements(a.plan->'entries') b,
                   jsonb_array_elements(b->'sources') s WHERE s->>'revision_id'=item_->>'revision_id'))
      THEN RETURN jsonb_build_object('state','rewind_required'); END IF;
    next_:=p_round+1;
    UPDATE mission_control.unit SET status='ready',wait_reason=NULL,wait_detail=NULL,
      release_result='release',ready_at=now(),updated_at=now(),
      expansion=coalesce(expansion,'{}')||jsonb_build_object('review',jsonb_build_object(
      'kind',p_action,'feedback',coalesce(p_payload->>'feedback',''),'prior',item_,
      'round',next_,'task',p_address,'clean',coalesce(p_payload->'clean','false')))
      WHERE run_id=p_run AND address=item_->>'address' AND status='accepted' AND attempt=(item_->>'attempt')::integer;
    IF NOT FOUND THEN RETURN jsonb_build_object('state','stale_head'); END IF;
    UPDATE mission_control.unit SET status='blocked',release_result=NULL,wait_reason='upstream',
      wait_detail=item_->>'address',updated_at=now(),expansion=coalesce(expansion,'{}')||
      jsonb_build_object('review_round',next_,'prior_packet',p_display) WHERE run_id=p_run AND address=p_address;
  ELSIF p_action='edit_it_yourself' THEN
    SELECT * INTO cand_ FROM review_edit_candidate WHERE id=(p_payload->>'edited_ref')::uuid AND actor=p_actor AND run_id=p_run
      AND address=p_address AND round=p_round AND parent=(p_payload->>'parent')::uuid AND hash=p_payload->>'digest';
    IF NOT FOUND OR p_payload->>'parent' IS DISTINCT FROM p_payload->>'expected_head'
       OR NOT entries_ @> jsonb_build_array(jsonb_build_object('revision_id',cand_.parent)) THEN RETURN jsonb_build_object('state','wrong_subject'); END IF;
    edited_:=commit_reviewed_edit(cand_.parent,p_actor,cand_.id,p_act,cand_.hash,cand_.size::integer,cand_.contract_hash,holder.scope);
    IF edited_->>'state'<>'edited' THEN RETURN edited_; END IF;
    IF NOT held_ THEN
      UPDATE unit SET status='accepted',wait_reason=NULL,wait_detail=NULL,release_result='release',updated_at=now() WHERE run_id=p_run AND address=p_address;
    END IF;
  ELSIF p_action IN ('go_back','stop') THEN
    control_:=review_control_preview(p_run,p_address,p_round,p_actor,p_action,p_payload->>'stage');
    IF (control_->'payload') IS DISTINCT FROM p_payload THEN RETURN jsonb_build_object('state','stale_frontier'); END IF;
    IF p_action='stop' THEN
      IF holder.scope<>'' THEN RETURN jsonb_build_object('state','scope_unavailable'); END IF;
      PERFORM request_run_stop(p_run,p_actor);
    ELSE
      DELETE FROM fact WHERE run_id=p_run AND address IN (SELECT v->>'address' FROM jsonb_array_elements(control_->'frontier') v);
      DELETE FROM accepted_head WHERE run_id=p_run AND address IN (SELECT v->>'address' FROM jsonb_array_elements(control_->'frontier') v);
      DELETE FROM edge_outcome WHERE run_id=p_run AND consumer IN (SELECT v->>'address' FROM jsonb_array_elements(control_->'frontier') v);
      UPDATE unit SET status='blocked',wait_reason='upstream',wait_detail=NULL,held=false,reason=NULL,reason_detail=NULL,
        ready_at=NULL,release_result=NULL,updated_at=now(),expansion=NULL WHERE run_id=p_run AND address IN
          (SELECT v->>'address' FROM jsonb_array_elements(control_->'frontier') v);
      UPDATE unit SET expansion=jsonb_build_object('review_round',p_round+1,'prior_packet',p_display,'cycle',(p_payload->>'cycle')::integer+1)
        WHERE run_id=p_run AND address=p_address;
    END IF;
  ELSE RETURN jsonb_build_object('state','action_unavailable'); END IF;
  IF held_ AND p_action IN ('accept','edit_it_yourself') THEN
    UPDATE unit SET status='ready',wait_reason='paused',wait_detail='held_review',release_result=NULL,
      ready_at=now(),updated_at=now(),expansion=coalesce(expansion,'{}')||jsonb_build_object(
      'review_round',p_round+1,'prior_packet',p_display) WHERE run_id=p_run AND address=p_address;
  ELSE
    held_:=NULL;
  END IF;
  receipt_:=jsonb_build_object('state','effective','actor',p_actor,'passkey',p_key,'act',p_act,'run_id',p_run,
    'address',p_address,'round',p_round,'action',p_action,'packet_hash',p_display,'request_id',p_request,
    'payload',p_payload,'scope',holder.scope)||jsonb_strip_nulls(jsonb_build_object('edited',edited_,'control',control_,'held',held_));
  IF p_action IN ('accept','edit_it_yourself') AND EXISTS (
    SELECT FROM effective_run_configuration c, jsonb_array_elements(c.graph::jsonb->'exports') e
    WHERE c.run_id=p_run AND e->'after' ? p_address
  ) THEN
    UPDATE unit SET expansion=coalesce(expansion,'{}')||jsonb_build_object('signed_review',jsonb_build_object(
      'round',p_round,'act',p_act,'packet_hash',p_display,'revisions',(
        SELECT jsonb_agg(CASE WHEN edited_->>'parent'=v->>'revision_id' THEN edited_->'revision_id'
          ELSE v->'revision_id' END ORDER BY ordinal)
        FROM jsonb_array_elements(entries_) WITH ORDINALITY AS item(v,ordinal))))
    WHERE run_id=p_run AND address=p_address;
  END IF;
  PERFORM mission_control.append_event(p_run,holder.scope,'review.resolved',p_address,holder.attempt,receipt_);
  pos_:=mission_control.take_positions(p_run,1);
  UPDATE mission_control.run_journal SET position=pos_ WHERE run_id=p_run AND tx=txid_current() AND position IS NULL;
  UPDATE mission_control.run_head SET position=pos_,hint=true,hint_set_at=now() WHERE run_id=p_run AND scope=holder.scope;
  receipt_:=receipt_||jsonb_build_object('position',pos_);
  -- The reviewed snapshot at this position: its signed act, the heads and the other settled units.
  INSERT INTO mission_control.review_point(tenant_id,run_id,address,round,act,packet_hash,revisions,heads,settled,held,position)
  SELECT r.tenant_id,p_run,p_address,p_round,p_act,p_display,u.expansion#>'{signed_review,revisions}',
    coalesce((SELECT jsonb_agg(to_jsonb(v) ORDER BY v.address,v.output) FROM (
      SELECT DISTINCT ON(h.address,h.output) h.address,h.output,h.revision_id,o.attempt,o.hash,o.size,j.position,
        coalesce((SELECT d->'facts' FROM jsonb_array_elements(j.body->'decisions') d
          WHERE d->>'address'=h.address AND d->>'status'='accepted' LIMIT 1),'{}') facts
      FROM accepted_head_history h JOIN output_revision o
        ON o.tenant_id=h.tenant_id AND o.run_id=h.run_id AND o.revision_id=h.revision_id
      JOIN run_journal j ON j.tenant_id=h.tenant_id AND j.run_id=h.run_id
        AND j.tx=h.decision_tx AND (j.kind='decision' OR j.event_type='output.edited')
      WHERE h.tenant_id=r.tenant_id AND h.run_id=p_run AND j.position<=pos_
      ORDER BY h.address,h.output,j.position DESC) v),'[]'),
    coalesce((SELECT jsonb_object_agg(s.address,jsonb_strip_nulls(jsonb_build_object('status',s.status,
        'attempt',s.attempt,'reason',s.reason,'release_result',s.release_result)))
      FROM unit s WHERE s.run_id=p_run AND s.address<>p_address
        AND s.status IN ('accepted','rejected','failed','cancelled','skipped','invalidated') AND NOT s.held),'{}'),
    coalesce(held_,false),pos_
  FROM unit u WHERE u.run_id=p_run AND u.address=p_address AND u.expansion#>>'{signed_review,round}'=p_round::text
    AND u.expansion#>>'{signed_review,act}'=p_act::text;
  INSERT INTO mission_control.checkpoint_resolution VALUES(r.tenant_id,p_run,p_address,p_round,p_actor,p_request,p_hash,receipt_);
  RETURN receipt_;
END
$$;
