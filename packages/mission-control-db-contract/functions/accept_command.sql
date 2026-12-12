CREATE FUNCTION mission_control.accept_command(p_run_id uuid,p_address text,p_attempt integer,p_generation integer,p_actor uuid,p_operation text,p_request text,p_kind text,p_payload jsonb,p_digest text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE cmd mission_control.addressed_command%ROWTYPE; pos bigint; item jsonb; state text:='accepted';
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('scopes:'||p_run_id,0));
  IF NOT mission_control.steering_authorized(p_run_id,p_actor,p_operation) THEN RETURN '{"state":"unavailable"}'; END IF;
  PERFORM pg_advisory_xact_lock(hashtextextended('command:'||p_actor||':'||p_request,0));
  SELECT * INTO cmd FROM mission_control.addressed_command WHERE actor=p_actor AND request_id=p_request AND tenant_id=mission_control.current_tenant();
  IF FOUND THEN
    IF cmd.digest<>p_digest THEN RETURN '{"state":"MCF01"}'; END IF;
  ELSE
    IF NOT mission_control.steering_live(p_run_id,p_address,p_attempt,p_generation) THEN state:='stale';
    ELSIF p_kind IN ('relay','interrupt') AND mission_control.native_child_drive(p_run_id,p_address,p_attempt) THEN state:='unsupported_target';
    END IF;
    IF p_kind='add_context' THEN
      FOR item IN SELECT value FROM jsonb_array_elements(p_payload->'attachments') LOOP
        IF NOT EXISTS(SELECT 1 FROM mission_control.steering_file f JOIN mission_control.blob b ON b.tenant_id=f.tenant_id AND b.hash=f.hash
          WHERE f.run_id=p_run_id AND f.address=p_address AND f.attempt=p_attempt AND f.generation=p_generation AND f.actor=p_actor
          AND f.ref=item->>'ref' AND f.hash=item->>'hash' AND b.state='present') THEN RETURN '{"state":"unavailable"}'; END IF;
      END LOOP;
    END IF;
    pos:=mission_control.command_event(p_run_id,p_address,p_attempt,CASE WHEN state='accepted' THEN 'command.accepted' ELSE 'command.refused' END,
        jsonb_build_object('actor',p_actor,'request_id',p_request,'digest',p_digest,'kind',p_kind,'generation',p_generation,'disposition',state));
    INSERT INTO mission_control.addressed_command(tenant_id,run_id,address,attempt,generation,actor,request_id,kind,payload,digest,received,disposition,operation)
      VALUES(mission_control.current_tenant(),p_run_id,p_address,p_attempt,p_generation,p_actor,p_request,p_kind,p_payload,p_digest,pos,state,p_operation) RETURNING * INTO cmd;
  END IF;
  RETURN jsonb_build_object('state',CASE WHEN cmd.disposition='stale' THEN 'MCF02' ELSE cmd.disposition END,'request_id',cmd.request_id,'actor',cmd.actor,
      'kind',cmd.kind,'digest',cmd.digest,'received',cmd.received,'seen',cmd.seen,'applied',cmd.applied,'boundary',cmd.boundary,
      'target',jsonb_build_object('run_id',cmd.run_id,'address',cmd.address,'attempt',cmd.attempt,'generation',cmd.generation));
END
$$;
