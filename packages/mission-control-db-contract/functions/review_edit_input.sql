CREATE FUNCTION mission_control.review_edit_input(p_run uuid,p_task text,p_round integer,p_actor uuid,p_parent uuid,
 p_hash text,p_size integer) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE display_ jsonb; h_ record; win_ record; candidate_ uuid;
BEGIN
 display_:=review_packet_for(p_run,p_task,p_round,p_actor);
 IF display_ IS NULL OR NOT EXISTS(SELECT FROM jsonb_array_elements(display_#>'{packet,entries}') x WHERE x->>'revision_id'=p_parent::text)
    OR NOT EXISTS(SELECT FROM unit u JOIN run r ON r.id=u.run_id WHERE u.run_id=p_run AND u.address=p_task
      AND r.status='active' AND u.status='waiting' AND u.wait_detail='checkpoint_review' AND coalesce((u.expansion->>'review_round')::integer,1)=p_round)
 THEN RETURN NULL; END IF;
 SELECT o.*,a.configuration_hash INTO STRICT h_ FROM output_revision o JOIN unit_attempt a ON
  (a.run_id,a.address,a.attempt)=(o.run_id,o.address,o.attempt) WHERE o.revision_id=p_parent;
 -- A loop's projected export is checked as its winning iteration's producer wrote it: that attempt's seal,
 -- contract and stated claims, through the sealed loop_selection binding the export freeze follows.
 SELECT w.output,w.contract_hash,w.stated,wa.configuration_hash INTO win_ FROM unit_attempt a
   JOIN output_revision w ON w.run_id=a.run_id AND w.hash=h_.hash
     AND w.revision_id=(a.plan#>>ARRAY['loop_selection',h_.output,'revision_id'])::uuid
   JOIN unit_attempt wa ON (wa.run_id,wa.address,wa.attempt)=(w.run_id,w.address,w.attempt)
   WHERE (a.run_id,a.address,a.attempt)=(h_.run_id,h_.address,h_.attempt);
 IF display_#>>'{packet,rejudge_edit}'='true' THEN RETURN jsonb_build_object('state','rejudge_required'); END IF;
 IF p_hash IS NULL THEN RETURN jsonb_build_object('state','editable',
     'contract_hash',coalesce(win_.contract_hash,h_.contract_hash),'media_type',h_.media_type,
     'output',coalesce(win_.output,h_.output),'configuration_hash',coalesce(win_.configuration_hash,h_.configuration_hash),
     'stated',coalesce(win_.stated,h_.stated)-'assessment'); END IF;
 IF NOT EXISTS(SELECT FROM blob WHERE tenant_id=current_tenant() AND hash=p_hash AND size=p_size AND state='present') THEN RETURN NULL; END IF;
 INSERT INTO review_edit_candidate(tenant_id,run_id,address,round,actor,parent,hash,size,contract_hash)
   VALUES(current_tenant(),p_run,p_task,p_round,p_actor,p_parent,p_hash,p_size,h_.contract_hash)
   ON CONFLICT DO NOTHING RETURNING id INTO candidate_;
 IF candidate_ IS NULL THEN SELECT id INTO candidate_ FROM review_edit_candidate WHERE run_id=p_run AND address=p_task
    AND round=p_round AND actor=p_actor AND parent=p_parent AND hash=p_hash; END IF;
 PERFORM use_blob(current_tenant(),p_hash,'review_edit_candidate',candidate_::text);
 RETURN jsonb_build_object('state','prepared','edited_ref',candidate_,'digest',p_hash,'parent',p_parent,'expected_head',p_parent);
END $$;
