-- 12 §8. Retain the first fenced compute result for an authorized replay.
CREATE FUNCTION mission_control.finish_operator_result(p_run_id uuid, p_address text, p_attempt integer, p_key text, p_holder uuid, p_hash text, p_failure jsonb) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_row mission_control.operator_result%ROWTYPE;
BEGIN
  SELECT * INTO v_row FROM mission_control.operator_result WHERE cache_key=p_key AND run_id=p_run_id
      AND address=p_address AND attempt=p_attempt AND holder=p_holder FOR UPDATE;
  IF NOT FOUND THEN RETURN false; END IF;
  IF v_row.state <> 'claimed' THEN
    RETURN v_row.result_hash IS NOT DISTINCT FROM p_hash AND v_row.failure IS NOT DISTINCT FROM p_failure;
  END IF;
  IF (p_hash IS NULL) = (p_failure IS NULL) THEN RAISE EXCEPTION 'Expected a result or failure'; END IF;
  IF p_hash IS NOT NULL THEN
    PERFORM mission_control.use_blob(mission_control.current_tenant(),p_hash,'unit_attempt',
       p_run_id::text||'/'||p_address||'/'||p_attempt::text||'/operator/'||p_key);
  END IF;
  UPDATE mission_control.operator_result SET state=CASE WHEN p_hash IS NULL THEN 'refused' ELSE 'committed' END,
      result_hash=p_hash,failure=p_failure WHERE cache_key=p_key AND holder=p_holder AND tenant_id=v_row.tenant_id;
  RETURN true;
END
$$;
