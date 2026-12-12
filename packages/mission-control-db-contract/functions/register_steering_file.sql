CREATE FUNCTION mission_control.register_steering_file(p_run_id uuid,p_address text,p_attempt integer,p_generation integer,p_actor uuid,p_operation text,p_ref text,p_hash text,p_commit boolean) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE existing text;
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('scopes:'||p_run_id,0));
  IF NOT mission_control.steering_authorized(p_run_id,p_actor,p_operation) THEN RETURN '{"state":"unavailable"}'; END IF;
  SELECT hash INTO existing FROM mission_control.steering_file WHERE run_id=p_run_id AND address=p_address AND attempt=p_attempt
    AND generation=p_generation AND actor=p_actor AND ref=p_ref;
  IF FOUND THEN RETURN jsonb_build_object('state',CASE WHEN existing=p_hash THEN 'granted' ELSE 'MCF01' END,'ref',p_ref,'hash',existing); END IF;
  IF NOT mission_control.steering_live(p_run_id,p_address,p_attempt,p_generation) THEN RETURN '{"state":"MCF02"}'; END IF;
  IF NOT p_commit THEN RETURN '{"state":"eligible"}'; END IF;
  IF p_ref !~ '^[A-Za-z][A-Za-z0-9_-]{0,63}$' OR NOT EXISTS (SELECT 1 FROM mission_control.blob WHERE
    tenant_id=mission_control.current_tenant() AND hash=p_hash AND size<=65536 AND state='present') THEN RETURN '{"state":"invalid"}'; END IF;
  INSERT INTO mission_control.steering_file VALUES(mission_control.current_tenant(),p_run_id,p_address,p_attempt,p_generation,p_actor,p_ref,p_hash);
  RETURN jsonb_build_object('state','granted','ref',p_ref,'hash',p_hash);
END
$$;
