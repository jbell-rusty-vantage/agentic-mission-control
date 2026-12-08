-- Claim the next page in arrival order. A replacement Temporal activity has a higher driver tuple.
CREATE FUNCTION mission_control.claim_commands(p_run_id uuid,p_address text,p_attempt integer,p_generation integer,p_claimant uuid,p_drive integer,p_retry integer,p_known text[]) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE cmd mission_control.addressed_command%ROWTYPE; pos bigint; items jsonb:='[]'; driver_key integer[]:=ARRAY[p_drive,p_retry];
BEGIN
  IF NOT EXISTS(SELECT 1 FROM mission_control.addressed_command WHERE run_id=p_run_id AND address=p_address AND attempt=p_attempt
      AND generation=p_generation AND disposition IN ('accepted','applied') AND NOT(received::text=ANY(p_known))) THEN RETURN items; END IF;
  PERFORM pg_advisory_xact_lock(hashtextextended('scopes:'||p_run_id,0));
  IF NOT mission_control.steering_live(p_run_id,p_address,p_attempt,p_generation) THEN RETURN items; END IF;
  FOR cmd IN SELECT * FROM mission_control.addressed_command WHERE run_id=p_run_id AND address=p_address AND attempt=p_attempt
    AND generation=p_generation AND disposition IN ('accepted','applied') AND NOT(received::text=ANY(p_known)) ORDER BY received LIMIT 16 FOR UPDATE LOOP
    IF NOT mission_control.steering_authorized(p_run_id,cmd.actor,'accept_command') THEN
      IF cmd.disposition='accepted' THEN
        pos:=mission_control.command_event(p_run_id,p_address,p_attempt,'command.refused',jsonb_build_object('digest',cmd.digest,'reason','revoked'));
        UPDATE mission_control.addressed_command SET disposition='revoked' WHERE run_id=p_run_id AND received=cmd.received;
      END IF;
      CONTINUE;
    END IF;
    IF cmd.kind IN ('relay','interrupt') AND mission_control.native_child_drive(p_run_id,p_address,p_attempt) THEN
      IF cmd.disposition='accepted' THEN
        pos:=mission_control.command_event(p_run_id,p_address,p_attempt,'command.refused',jsonb_build_object('digest',cmd.digest,'reason','unsupported_target'));
        UPDATE mission_control.addressed_command SET disposition='unsupported_target' WHERE run_id=p_run_id AND received=cmd.received;
      END IF;
      CONTINUE;
    END IF;
    IF cmd.driver>driver_key THEN RETURN '{"state":"stale_claimant"}'; END IF;
    IF cmd.disposition='accepted' AND cmd.claimant IS DISTINCT FROM p_claimant THEN
      IF cmd.driver=driver_key AND cmd.expires_at>clock_timestamp() THEN RETURN '{"state":"busy"}'; END IF;
      pos:=mission_control.command_event(p_run_id,p_address,p_attempt,'command.claimed',jsonb_build_object('digest',cmd.digest,'claimant',p_claimant,'generation',p_generation));
      UPDATE mission_control.addressed_command SET claimant=p_claimant,driver=driver_key,expires_at=clock_timestamp()+interval '30 seconds',seen=pos
        WHERE run_id=p_run_id AND received=cmd.received;
    END IF;
    items:=items||jsonb_build_array(jsonb_build_object('request_id',cmd.request_id,'actor',cmd.actor,'digest',cmd.digest,'kind',cmd.kind,
       'payload',cmd.payload,'received',cmd.received,'state',cmd.disposition,
       'sender_kind',(SELECT kind FROM mission_control.principal WHERE id=cmd.actor)));
  END LOOP;
  RETURN items;
END
$$;
