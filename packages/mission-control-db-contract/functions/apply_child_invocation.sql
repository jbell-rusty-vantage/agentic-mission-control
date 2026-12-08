-- Apply one child verb on the trusted mc_unit path. A run lock orders it against a stop.
CREATE FUNCTION mission_control.apply_child_invocation(
  p_run_id uuid, p_parent text, p_attempt integer, p_session integer, p_actor text, p_call text,
  p_digest text, p_verb text, p_name text, p_fields jsonb
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE
  tenant uuid := mission_control.current_tenant();
  child mission_control.subagent_session%ROWTYPE;
  inv mission_control.subagent_invocation%ROWTYPE;
  result jsonb; pos bigint; slot_limit integer; env jsonb; profile jsonb;
  chosen text := p_name; serial integer := 1; request_ref text := p_fields->>'request_hash';
  reply_ref text := p_fields->>'reply_hash'; outcome text; generation integer;
BEGIN
  IF p_actor IS NULL OR p_call IS NULL OR length(p_call) NOT BETWEEN 1 AND 256 OR
     p_digest !~ '^sha256:[0-9a-f]{64}$' OR p_digest IS NULL THEN RETURN '{"error":"invalid_invocation"}'; END IF;
  PERFORM pg_advisory_xact_lock(hashtextextended('scopes:' || p_run_id,0));
  IF NOT EXISTS(SELECT 1 FROM mission_control.unit_attempt a WHERE a.run_id=p_run_id AND
     a.tenant_id=tenant AND a.address=p_parent AND a.attempt=p_attempt) THEN RETURN '{"error":"unknown_owner"}'; END IF;
  SELECT * INTO inv FROM mission_control.subagent_invocation i WHERE
    (i.run_id,i.parent,i.attempt,i.session,i.actor,i.call_id)=(p_run_id,p_parent,p_attempt,p_session,p_actor,p_call);
  IF FOUND THEN
    IF inv.digest<>p_digest THEN RETURN '{"error":"invocation_conflict"}'; END IF;
    RETURN inv.reply;
  END IF;
  IF NOT mission_control.steering_live(p_run_id,p_parent,p_attempt,p_session) THEN
    RETURN '{"error":"owner_stopped"}';
  END IF;
  IF p_actor<>'' AND (p_actor IS DISTINCT FROM p_name OR p_verb NOT IN ('begin','report','ask_back','fault')) THEN
    RETURN '{"error":"wrong_caller"}';
  END IF;
  IF p_actor='' AND p_verb IN ('begin','report','ask_back','fault') THEN RETURN '{"error":"wrong_caller"}'; END IF;
  IF (request_ref IS NOT NULL AND NOT mission_control.blob_present(tenant,request_ref)) OR
     (reply_ref IS NOT NULL AND NOT mission_control.blob_present(tenant,reply_ref)) THEN RETURN '{"error":"body_absent"}'; END IF;
  SELECT * INTO child FROM mission_control.subagent_session s WHERE
    (s.run_id,s.parent,s.attempt,s.session,s.name)=(p_run_id,p_parent,p_attempt,p_session,p_name) FOR UPDATE;
  IF p_verb IN ('spawn','native_spawn') THEN
    IF chosen IS NULL OR chosen !~ '^[a-z0-9][a-z0-9_-]{0,47}$' OR request_ref IS NULL THEN RETURN '{"error":"invalid_spawn"}'; END IF;
    SELECT c.graph::jsonb->'stages'->u.stage->'environment' INTO env
      FROM mission_control.effective_run_configuration c JOIN mission_control.unit u ON c.run_id=u.run_id
      WHERE c.run_id=p_run_id AND u.address=p_parent;
    env:=coalesce(env->'values',env);
    SELECT item INTO profile FROM jsonb_array_elements(env->'roster'->'value') item
      WHERE coalesce(item->>'name',split_part(split_part(item->>'use',':',2),'@',1))=p_fields->>'profile';
    IF profile IS NULL THEN RETURN '{"error":"SUBAGENT_UNKNOWN"}'; END IF;
    slot_limit := (env->'max_alive'->>'value')::integer;
    IF slot_limit IS NOT NULL AND slot_limit <= (SELECT count(*) FROM mission_control.subagent_session s
        WHERE (s.run_id,s.parent,s.attempt)=(p_run_id,p_parent,p_attempt)
        AND s.state<>'closed' AND (s.path='tool' OR s.state='running')) THEN
      result := '{"error":"SUBAGENT_CEILING"}';
    ELSE
      WHILE EXISTS(SELECT 1 FROM mission_control.subagent_session s WHERE
        (s.run_id,s.parent,s.attempt,s.session,s.name)=(p_run_id,p_parent,p_attempt,p_session,chosen)) LOOP
        serial:=serial+1; chosen:=p_name||'.'||serial;
      END LOOP;
      INSERT INTO mission_control.subagent_session(tenant_id,run_id,parent,attempt,session,name,profile,profile_hash,path,thread_id,state,exchange)
        VALUES(tenant,p_run_id,p_parent,p_attempt,p_session,chosen,p_fields->>'profile',p_fields->>'profile_hash',
          CASE WHEN p_verb='spawn' THEN 'tool' ELSE 'native' END,gen_random_uuid(),
          CASE WHEN p_verb='spawn' THEN 'requested' ELSE 'running' END,1) RETURNING * INTO child;
      INSERT INTO mission_control.subagent_exchange(tenant_id,run_id,parent,attempt,session,name,number,request_hash)
        VALUES(tenant,p_run_id,p_parent,p_attempt,p_session,chosen,1,request_ref);
    END IF;
  ELSIF p_verb='status' THEN
    SELECT coalesce(jsonb_agg(jsonb_build_object('name',s.name,'state',s.state,'exchange',s.exchange)
      ORDER BY s.created_at,s.name),'[]'::jsonb) INTO result FROM mission_control.subagent_session s
      WHERE (s.run_id,s.parent,s.attempt,s.session)=(p_run_id,p_parent,p_attempt,p_session)
        AND (NOT (p_fields ? 'names') OR (p_fields->'names') ? s.name);
  ELSIF p_verb='wait' THEN
    WITH pending AS (SELECT x.name,x.number FROM mission_control.subagent_exchange x
      WHERE (x.run_id,x.parent,x.attempt,x.session)=(p_run_id,p_parent,p_attempt,p_session)
        AND x.reply_kind IS NOT NULL AND x.consumed IS NULL
        AND (NOT (p_fields ? 'names') OR (p_fields->'names') ? x.name)
      ORDER BY x.delivered,x.name,x.number LIMIT 8), got AS (
      UPDATE mission_control.subagent_exchange e SET consumed=p_call FROM pending
      WHERE (e.run_id,e.parent,e.attempt,e.session,e.name,e.number)=
            (p_run_id,p_parent,p_attempt,p_session,pending.name,pending.number)
      RETURNING e.name,e.number,e.reply_kind,e.reply_hash,e.delivered)
    SELECT jsonb_build_object('replies',coalesce(jsonb_agg(jsonb_build_object('name',name,'exchange',number,
      'kind',reply_kind,'reply_hash',reply_hash) ORDER BY delivered,name,number),'[]'::jsonb),
      'timed_out',count(*)=0) INTO result FROM got;
    IF (result->>'timed_out')::boolean AND NOT coalesce((p_fields->>'timeout')::boolean,false) THEN RETURN result; END IF;
  ELSIF child.name IS NULL THEN result:='{"error":"SUBAGENT_UNKNOWN"}';
  ELSIF p_verb IN ('begin','report','ask_back','fault') AND
      (p_fields->>'exchange')::integer IS DISTINCT FROM child.exchange THEN result:='{"error":"stale_exchange"}';
  ELSIF p_verb='begin' AND child.path='tool' AND child.state IN ('requested','running') THEN
    UPDATE mission_control.subagent_session SET state='running' WHERE
        (run_id,parent,attempt,session,name)=(p_run_id,p_parent,p_attempt,p_session,chosen) RETURNING * INTO child;
  ELSIF p_verb IN ('report','ask_back','fault','interrupt','close') THEN
    IF p_verb='close' AND child.state='closed' THEN result:=jsonb_build_object('name',chosen,'state','closed','exchange',child.exchange);
    ELSIF p_verb <> 'close' AND child.state <> 'running' THEN result:='{"error":"stale_exchange"}';
    ELSE
      outcome:=CASE p_verb WHEN 'ask_back' THEN 'question' WHEN 'interrupt' THEN 'interrupted'
        WHEN 'close' THEN 'closed' ELSE p_verb END;
      IF outcome IN ('question','report') AND reply_ref IS NULL THEN RETURN '{"error":"body_absent"}'; END IF;
      pos:=mission_control.command_event(p_run_id,p_parent,p_attempt,'subagent.exchange_replied',
          jsonb_build_object('name',chosen,'exchange',child.exchange,'kind',outcome,'reply_hash',reply_ref));
      UPDATE mission_control.subagent_exchange SET reply_kind=outcome,reply_hash=reply_ref,delivered=pos
        WHERE (run_id,parent,attempt,session,name,number)=(p_run_id,p_parent,p_attempt,p_session,chosen,child.exchange)
        AND reply_kind IS NULL;
      UPDATE mission_control.subagent_session SET state=CASE outcome WHEN 'question' THEN 'waiting_caller'
        WHEN 'closed' THEN 'closed' ELSE 'finished' END WHERE
        (run_id,parent,attempt,session,name)=(p_run_id,p_parent,p_attempt,p_session,chosen) RETURNING * INTO child;
    END IF;
  ELSIF ((p_verb='resume' AND child.state='finished') OR (p_verb='send' AND child.state='waiting_caller'))
     AND child.path='tool' AND request_ref IS NOT NULL THEN
    UPDATE mission_control.subagent_session SET state='requested', exchange=exchange+1 WHERE
      (run_id,parent,attempt,session,name)=(p_run_id,p_parent,p_attempt,p_session,chosen) RETURNING * INTO child;
    INSERT INTO mission_control.subagent_exchange(tenant_id,run_id,parent,attempt,session,name,number,request_hash)
      VALUES(tenant,p_run_id,p_parent,p_attempt,p_session,chosen,child.exchange,request_ref);
  ELSE result:='{"error":"invalid_state"}'; END IF;
  IF result IS NULL THEN
    pos:=mission_control.command_event(p_run_id,p_parent,p_attempt,'subagent.'||p_verb,
      jsonb_build_object('name',chosen,'generation',p_session,'exchange',child.exchange,'state',child.state));
    result:=jsonb_build_object('name',chosen,'state',child.state,'exchange',child.exchange,
      'address',p_parent||'/attempt:'||p_attempt||'/session:'||p_session||'/sub:'||chosen,
      'thread_id',child.thread_id,'position',pos);
  END IF;
  INSERT INTO mission_control.subagent_invocation VALUES(tenant,p_run_id,p_parent,p_attempt,p_session,p_actor,p_call,p_digest,result);
  RETURN result;
END
$$;
