-- 13 §5.1: consume the displayed review after fresh authority, validation, and head comparison.
CREATE FUNCTION mission_control.confirm_output_edit(p_request uuid,p_actor uuid,p_parent uuid,
   p_hash text,p_size integer,p_contract text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE grant_ jsonb; parent_ output_revision%ROWTYPE; original entry%ROWTYPE; q stage_request%ROWTYPE;
  fresh uuid:=gen_random_uuid(); curr uuid; active boolean; seq_ integer; rev integer; pos bigint;
  prefix text; key_ text; reply_ jsonb;
BEGIN
  grant_:=inspect_output_edit(p_request,p_actor,p_parent,p_hash);
  IF grant_->>'state' IS DISTINCT FROM 'approved' THEN RETURN COALESCE(grant_,jsonb_build_object('state','unavailable')); END IF;
  SELECT * INTO STRICT parent_ FROM output_revision WHERE revision_id=p_parent;
  prefix:=grant_->>'scope';
  PERFORM pg_advisory_xact_lock(hashtextextended('tick:'||parent_.run_id||':'||prefix,0));
  PERFORM 1 FROM run_head WHERE run_id=parent_.run_id AND scope=prefix FOR UPDATE;
  SELECT * INTO STRICT q FROM stage_request WHERE request_ref=p_request FOR UPDATE;
  grant_:=inspect_output_edit(p_request,p_actor,p_parent,p_hash);
  IF grant_->>'state' IS DISTINCT FROM 'approved' THEN RETURN COALESCE(grant_,jsonb_build_object('state','unavailable')); END IF;
  -- The review packet must already include this source. A reviewer of another output cannot edit it.
  SELECT u.status='running' AND u.attempt=q.attempt AND a.settled_at IS NULL AND run.status='active'
      AND jsonb_path_exists(a.plan,'$.entries[*].sources[*] ? (@.revision_id == $rid)',
                            jsonb_build_object('rid',p_parent::text))
    INTO active FROM unit u JOIN unit_attempt a ON (a.run_id,a.address,a.attempt)=(u.run_id,u.address,q.attempt)
    JOIN run ON run.id=u.run_id WHERE u.run_id=q.run_id AND u.address=q.address FOR UPDATE OF u,a;
  IF active IS DISTINCT FROM true THEN RETURN jsonb_build_object('state','stale_review'); END IF;
  reply_:=commit_reviewed_edit(p_parent,p_actor,p_request,q.answer_ref,p_hash,p_size,p_contract,prefix);
  IF reply_->>'state'<>'edited' THEN RETURN reply_; END IF;
  fresh:=(reply_->>'revision_id')::uuid;
  INSERT INTO output_edit(tenant_id,request_ref,actor,parent,revision_id,argument_hash,reply)
    VALUES(q.tenant_id,p_request,p_actor,p_parent,fresh,p_hash,reply_);
  RETURN reply_ || jsonb_build_object('wake_scope',prefix);
END $$;
