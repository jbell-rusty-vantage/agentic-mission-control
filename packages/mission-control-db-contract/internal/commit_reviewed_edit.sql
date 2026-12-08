-- Shared chapter 13 writer; both invitation and checkpoint callers lock and authorize their displayed subject first.
CREATE FUNCTION mission_control.commit_reviewed_edit(p_parent uuid,p_actor uuid,p_request uuid,p_answer uuid,p_hash text,p_size integer,
 p_contract text,prefix text) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE parent_ output_revision%ROWTYPE;original entry%ROWTYPE;fresh uuid:=gen_random_uuid();curr uuid;
 seq_ integer;rev integer;pos bigint;key_ text;reply_ jsonb;
BEGIN
 SELECT * INTO STRICT parent_ FROM output_revision WHERE revision_id=p_parent AND tenant_id=current_tenant();
  SELECT r.revision_id INTO curr FROM accepted_head_history h JOIN output_revision r USING(revision_id)
    JOIN run_journal j ON j.run_id=h.run_id AND j.tx=h.decision_tx AND (j.kind='decision' OR j.event_type='output.edited')
    WHERE h.run_id=parent_.run_id AND h.address=parent_.address AND h.output=parent_.output ORDER BY j.position DESC LIMIT 1;
  IF curr IS DISTINCT FROM p_parent THEN RETURN jsonb_build_object('state','stale_head'); END IF;
  IF p_contract IS DISTINCT FROM parent_.contract_hash OR NOT EXISTS (
    SELECT 1 FROM blob WHERE tenant_id=parent_.tenant_id AND hash=p_hash AND size=p_size AND state='present')
    THEN RETURN jsonb_build_object('state','invalid'); END IF;
  SELECT * INTO STRICT original FROM entry WHERE id=p_parent;
  key_:='person-edit:'||p_request::text;
  SELECT COALESCE(max(seq),0)+1 INTO seq_ FROM entry WHERE run_id=parent_.run_id AND address=original.address;
  SELECT max(revision)+1 INTO rev FROM output_revision WHERE run_id=parent_.run_id AND address=parent_.address
    AND attempt=parent_.attempt AND output=parent_.output;
  pos:=take_positions(parent_.run_id,2);
  INSERT INTO entry(tenant_id,id,run_id,unit_address,attempt,session,sub,seq,key,key_hash,position,kind,
       kind_version,state,time,actor,facts,body_hash,body_size,body_media_type,trust,terms,not_kept,recorded_at)
    VALUES(parent_.tenant_id,fresh,parent_.run_id,parent_.address,parent_.attempt,original.session,original.sub,seq_,key_,
      'sha256:'||encode(sha256(convert_to(key_,'UTF8')),'hex'),pos,'output_submitted',1,'closed',now(),
      jsonb_build_object('kind','person','ref',p_actor),jsonb_build_object('name',parent_.output,
        'edited_parent',p_parent,'request',p_request,'answer',p_answer),p_hash,p_size,parent_.media_type,
      'inside','cite',false,now());
  PERFORM use_blob(parent_.tenant_id,p_hash,'entry',fresh::text);
  INSERT INTO output_revision(tenant_id,revision_id,run_id,address,attempt,output,revision,hash,size,media_type,contract_hash,checks,stated)
    VALUES(parent_.tenant_id,fresh,parent_.run_id,parent_.address,parent_.attempt,parent_.output,rev,p_hash,p_size,
      parent_.media_type,p_contract,'[]',coalesce(parent_.stated,'{}')-'assessment');
  INSERT INTO accepted_head_history(tenant_id,run_id,address,output,revision_id,decision_tx)
    VALUES(parent_.tenant_id,parent_.run_id,parent_.address,parent_.output,fresh,txid_current());
  UPDATE accepted_head SET hash=p_hash,size=p_size,accepted_at=now()
    WHERE run_id=parent_.run_id AND address=parent_.address AND output=parent_.output;
  PERFORM append_event(parent_.run_id,prefix,'output.edited',parent_.address,parent_.attempt,
    jsonb_build_object('actor',p_actor,'request',p_request,'answer',p_answer,'revision_id',fresh,'parent',p_parent));
  UPDATE run_journal SET position=pos+1 WHERE run_id=parent_.run_id AND tx=txid_current() AND event_type='output.edited';
  UPDATE run_head SET position=pos+1,hint=true,hint_set_at=now() WHERE run_id=parent_.run_id AND scope=prefix;
  reply_:=jsonb_build_object('state','edited','run_id',parent_.run_id,'parent',p_parent,'revision_id',fresh,
    'revision',rev,'actor',p_actor,'hash',p_hash,'position',pos+1);
  RETURN reply_;
END $$;
