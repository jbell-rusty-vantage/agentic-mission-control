-- 13-transfer-and-outputs, section 8: called by the recorder when the typed evidence closes.
CREATE FUNCTION mission_control.record_output_outcome(p_entry_id uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  e mission_control.entry%ROWTYPE;
  disposition text;
  argument_hash text;
  operation_id text;
  metadata jsonb;
  registration jsonb;
  next_revision integer;
BEGIN
  SELECT * INTO STRICT e FROM mission_control.entry WHERE id = p_entry_id;
  IF e.kind = 'fault' THEN
    disposition := e.facts->>'kind';
    IF disposition NOT IN ('cut_short','declined') THEN RETURN; END IF;
    operation_id := e.key;
    argument_hash := e.facts->>'fingerprint';
  ELSE
    -- Historical recorder payloads had no canonical request digest. Preserve their old reader.
    IF NOT (e.facts ? 'request_hash') THEN RETURN; END IF;
    disposition := CASE e.kind WHEN 'output_submitted' THEN 'recorded' ELSE 'refused' END;
    operation_id := e.key;
    argument_hash := e.facts->>'request_hash';
  END IF;
  -- Serialize the revision counter across all sessions of the attempt, and fence settlement.
  PERFORM 1 FROM mission_control.unit u
    JOIN mission_control.unit_attempt a ON (a.run_id,a.address,a.attempt) = (u.run_id,u.address,u.attempt)
   WHERE u.run_id = e.run_id AND u.address = e.unit_address AND u.attempt = e.attempt
     AND a.settled_at IS NULL AND u.status IN ('running','paused')
   FOR UPDATE OF u,a;
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'MCD05', MESSAGE = 'STALE_HEAD',
      DETAIL = json_build_object('code','STALE_HEAD','field','attempt','retryable',false,
                                 'operation_id',operation_id)::text;
  END IF;
  IF disposition = 'recorded' THEN
    metadata := e.facts->'contract';
    SELECT COALESCE(max(revision),0) + 1 INTO next_revision FROM mission_control.output_revision
      WHERE run_id=e.run_id AND address=e.unit_address AND attempt=e.attempt AND output=e.facts->>'name';
    INSERT INTO mission_control.output_revision
      (tenant_id,revision_id,run_id,address,attempt,output,revision,hash,size,media_type,contract_hash,checks,stated)
      VALUES (e.tenant_id,e.id,e.run_id,e.unit_address,e.attempt,e.facts->>'name',next_revision,
              e.body_hash,e.body_size,e.body_media_type,metadata->>'hash',metadata->'checks',metadata->'stated');
    registration := metadata->'candidate_registration';
    IF jsonb_typeof(registration) = 'object' THEN
      INSERT INTO mission_control.output_candidate (tenant_id,revision_id,target,registration_key,intent,state)
        VALUES (e.tenant_id,e.id,registration->>'target',
                e.id::text || '/' || (registration->>'target'),registration,'pending');
    END IF;
  END IF;
  INSERT INTO mission_control.submit_outcome
    (tenant_id,run_id,address,attempt,session,sub,operation_id,argument_hash,outcome,entry_id,revision_id)
    VALUES (e.tenant_id,e.run_id,e.unit_address,e.attempt,e.session,e.sub,operation_id,
            argument_hash,disposition,e.id,CASE WHEN disposition = 'recorded' THEN e.id END);
END
$$;
