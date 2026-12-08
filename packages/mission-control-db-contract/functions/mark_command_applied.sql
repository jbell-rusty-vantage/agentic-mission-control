-- Applied means the typed addition has entered the durable generation mailbox. Adapter replay uses its stable digest.
CREATE FUNCTION mission_control.mark_command_applied(p_run_id uuid,p_address text,p_attempt integer,p_generation integer,p_received bigint,p_claimant uuid,p_boundary text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE cmd mission_control.addressed_command%ROWTYPE; pos bigint; state text:='applied';
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('scopes:'||p_run_id,0));
  SELECT * INTO cmd FROM mission_control.addressed_command WHERE run_id=p_run_id AND address=p_address
    AND attempt=p_attempt AND generation=p_generation AND received=p_received FOR UPDATE;
  IF NOT FOUND THEN RETURN '{"state":"unavailable"}'; END IF;
  IF cmd.claimant IS DISTINCT FROM p_claimant THEN RETURN '{"state":"stale_claimant"}'; END IF;
  IF cmd.disposition<>'accepted' THEN RETURN jsonb_build_object('state',cmd.disposition,'applied',cmd.applied); END IF;
  IF cmd.expires_at<=clock_timestamp() THEN RETURN '{"state":"stale_claimant"}'; END IF;
  IF NOT mission_control.steering_live(p_run_id,p_address,p_attempt,p_generation) THEN state:='stale';
  ELSIF NOT mission_control.steering_authorized(p_run_id,cmd.actor,'accept_command') THEN state:='revoked';
  ELSIF cmd.kind IN ('relay','interrupt') AND mission_control.native_child_drive(p_run_id,p_address,p_attempt) THEN state:='unsupported_target'; END IF;
  pos:=mission_control.command_event(p_run_id,p_address,p_attempt,CASE WHEN state='applied' THEN 'command.applied' ELSE 'command.refused' END,
    jsonb_build_object('digest',cmd.digest,'request_id',cmd.request_id,'generation',p_generation,'boundary',p_boundary,'claimant',p_claimant,'disposition',state));
  UPDATE mission_control.addressed_command SET applied=CASE WHEN state='applied' THEN pos END,disposition=state,boundary=p_boundary
    WHERE run_id=p_run_id AND received=p_received;
  RETURN jsonb_build_object('state',state,'position',pos);
END
$$;
