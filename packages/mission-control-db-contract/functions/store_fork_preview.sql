-- 15 §5.2. Register an authorized, expiring custody plan. Retries keep the original expiration.
CREATE FUNCTION mission_control.store_fork_preview(p_run uuid,p_actor uuid,p_operation text,p_request text,
  p_request_hash text,p_plan_hash text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE
  tenant_ uuid:=mission_control.current_tenant();
  row_ mission_control.fork_preview%ROWTYPE;
BEGIN
  IF NOT mission_control.steering_authorized(p_run,p_actor,p_operation) OR
     NOT mission_control.record_permitted(p_run,p_actor,'') THEN RETURN NULL; END IF;
  IF p_request IS NULL OR length(p_request) NOT BETWEEN 1 AND 128 OR p_request_hash IS NULL OR
     p_request_hash !~ '^sha256:[a-f0-9]{64}$' OR NOT mission_control.blob_present(tenant_,p_plan_hash) THEN
     RAISE EXCEPTION USING ERRCODE='MCF04', MESSAGE='fork_preview_invalid'; END IF;
  INSERT INTO mission_control.fork_preview(tenant_id,run_id,actor,request_id,request_hash,plan_hash,expires_at)
    VALUES (tenant_,p_run,p_actor,p_request,p_request_hash,p_plan_hash,now()+interval '30 minutes')
    ON CONFLICT (tenant_id,actor,request_id) DO NOTHING RETURNING * INTO row_;
  IF FOUND THEN
    PERFORM mission_control.use_blob(tenant_,p_plan_hash,'fork_preview',row_.id::text);
  ELSE
    SELECT * INTO row_ FROM mission_control.fork_preview WHERE tenant_id=tenant_ AND actor=p_actor AND request_id=p_request;
    IF (row_.run_id,row_.request_hash,row_.plan_hash) IS DISTINCT FROM (p_run,p_request_hash,p_plan_hash) THEN
      RETURN jsonb_build_object('state','conflict'); END IF;
  END IF;
  RETURN jsonb_build_object('state',CASE WHEN row_.expires_at>now() THEN 'prepared' ELSE 'expired' END,
    'plan_ref',row_.id,'hash',row_.plan_hash,'expires_at',row_.expires_at);
END
$$;
