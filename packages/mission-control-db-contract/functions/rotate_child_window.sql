-- A relayed exchange may be retried after its original reply is lost.
CREATE FUNCTION mission_control.rotate_child_window(p_run_id uuid,p_parent text,p_attempt integer,p_session integer,p_name text,p_exchange integer,p_generation integer,p_summary text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE c mission_control.subagent_session%ROWTYPE; w mission_control.subagent_window%ROWTYPE; address_ text;
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('scopes:'||p_run_id,0));
  SELECT * INTO c FROM mission_control.subagent_session s WHERE s.tenant_id=current_tenant() AND
    (s.run_id,s.parent,s.attempt,s.session,s.name)=(p_run_id,p_parent,p_attempt,p_session,p_name) FOR UPDATE;
  IF NOT FOUND OR c.state<>'running' OR c.exchange<>p_exchange OR c.path<>'tool' THEN RETURN '{"state":"stale"}'; END IF;
  address_:=p_parent||'/attempt:'||p_attempt||'/session:'||p_session||'/sub:'||p_name;
  SELECT * INTO w FROM mission_control.subagent_window s WHERE
    (s.run_id,s.parent,s.attempt,s.session,s.name,s.generation)=(p_run_id,p_parent,p_attempt,p_session,p_name,p_generation+1);
  IF NOT FOUND THEN
    IF NOT mission_control.steering_live(p_run_id,address_,p_attempt,p_generation)
      OR NOT mission_control.blob_present(c.tenant_id,p_summary) OR NOT EXISTS(SELECT 1 FROM mission_control.addressed_command d
        WHERE d.run_id=p_run_id AND d.address=address_ AND d.attempt=p_attempt AND d.generation=p_generation
        AND d.kind='relay' AND d.disposition='applied') THEN RETURN '{"state":"stale"}'; END IF;
    INSERT INTO mission_control.subagent_window VALUES(c.tenant_id,p_run_id,p_parent,p_attempt,p_session,p_name,p_generation+1,gen_random_uuid(),p_summary,p_exchange)
      RETURNING * INTO w;
    PERFORM mission_control.command_event(p_run_id,p_parent,p_attempt,'subagent.relayed',jsonb_build_object('name',p_name,
      'generation',w.generation,'source_exchange',w.source_exchange,'thread_id',w.thread_id,'summary_hash',w.summary_hash));
  ELSIF w.source_exchange<>p_exchange OR w.summary_hash<>p_summary THEN RETURN '{"state":"conflict"}'; END IF;
  RETURN jsonb_build_object('state','rotated','generation',w.generation,'thread_id',w.thread_id,'summary_hash',w.summary_hash);
END $$;
