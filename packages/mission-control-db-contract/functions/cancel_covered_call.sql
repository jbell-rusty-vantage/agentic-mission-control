-- A fenced parent cancellation is persistent even while the child waits without a timer.
CREATE FUNCTION mission_control.cancel_covered_call(p_run_id uuid,p_address text,p_attempt integer)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE child uuid;
BEGIN
  PERFORM 1 FROM mission_control.run WHERE id=p_run_id AND tenant_id=mission_control.current_tenant() FOR UPDATE;
  UPDATE mission_control.stage_call s SET cancel_requested=true
    WHERE s.run_id=p_run_id AND s.address=p_address AND s.attempt=p_attempt
      AND EXISTS (SELECT 1 FROM mission_control.unit u WHERE u.run_id=p_run_id
        AND u.address=p_address AND (u.status='cancelled' OR u.attempt>p_attempt))
    RETURNING callee_run_id INTO child;
  IF child IS NOT NULL THEN
    UPDATE mission_control.run_head SET hint=true,hint_set_at=now() WHERE run_id=child;
  END IF;
  RETURN child;
END
$$;
