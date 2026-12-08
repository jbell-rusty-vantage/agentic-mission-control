-- 12 §8. Serialize equal cache keys and verify that a current compute unit owns this request.
CREATE FUNCTION mission_control.claim_operator_result(p_run_id uuid, p_address text, p_attempt integer, p_key text, p_pin text, p_inputs jsonb, p_params_hash text, p_holder uuid, p_script boolean) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_tenant uuid;
  v_row mission_control.operator_result%ROWTYPE;
BEGIN
  SELECT r.tenant_id INTO STRICT v_tenant FROM mission_control.run r
    JOIN mission_control.unit u ON u.run_id=r.id JOIN mission_control.unit_attempt a
    ON (a.run_id,a.address,a.attempt)=(u.run_id,u.address,u.attempt)
    WHERE r.id=p_run_id AND u.kind='operator' AND u.status='running' AND a.settled_at IS NULL
      AND u.address=p_address AND u.attempt=p_attempt FOR SHARE OF u,a;
  INSERT INTO mission_control.operator_result
    (tenant_id,cache_key,pin,inputs,params_hash,run_id,address,attempt,holder,expires_at,state)
    VALUES (v_tenant,p_key,p_pin,p_inputs,p_params_hash,p_run_id,p_address,
        p_attempt,p_holder,now()+interval '30 seconds','claimed') ON CONFLICT DO NOTHING;
  SELECT * INTO STRICT v_row FROM mission_control.operator_result
    WHERE tenant_id=v_tenant AND cache_key=p_key FOR UPDATE;
  IF v_row.pin<>p_pin OR v_row.inputs<>p_inputs OR v_row.params_hash<>p_params_hash THEN
    RAISE EXCEPTION USING ERRCODE='MC511', MESSAGE='DECISION_CONFLICT';
  END IF;
  IF v_row.state<>'claimed' THEN
    RETURN jsonb_build_object('state',v_row.state,'result_hash',v_row.result_hash,'failure',v_row.failure);
  END IF;
  IF v_row.holder=p_holder THEN RETURN '{"state":"claimed"}'::jsonb; END IF;
  IF v_row.expires_at>now() THEN RETURN '{"state":"busy"}'::jsonb; END IF;
  IF p_script THEN RETURN '{"state":"uncertain"}'::jsonb; END IF;
  UPDATE mission_control.operator_result SET holder=p_holder, expires_at=now()+interval '30 seconds',
      run_id=p_run_id,address=p_address,attempt=p_attempt WHERE tenant_id=v_tenant AND cache_key=p_key;
  RETURN '{"state":"claimed"}'::jsonb;
END
$$;
