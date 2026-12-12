CREATE FUNCTION mission_control.increase_run_money(p_run_id uuid,p_actor uuid,p_operation text,p_payload jsonb) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE current_account mission_control.run_money_account%ROWTYPE; available numeric; committed numeric; next_value numeric; selected jsonb:=p_payload->'waiters'; payer_id uuid; total_spent numeric;
BEGIN
  IF p_payload->>'account' IS DISTINCT FROM p_run_id::text OR p_payload->>'metric'<>'USD' OR jsonb_typeof(selected)<>'array'
    OR p_payload->>'new_ceiling' !~ '^(0|[1-9][0-9]{0,10})(\.[0-9]{1,6})?$' THEN RETURN 'unavailable'; END IF;
  IF NOT mission_control.budget_authorized(p_run_id,p_actor,p_operation) THEN RETURN 'unavailable'; END IF;
  SELECT payer INTO payer_id FROM mission_control.run_money_account WHERE run_id=p_run_id;
  SELECT maximum_usd INTO available FROM mission_control.sponsor_money_account WHERE tenant_id=mission_control.current_tenant() AND payer=payer_id FOR UPDATE;
  IF NOT FOUND THEN RETURN 'unavailable'; END IF;
  SELECT * INTO current_account FROM mission_control.run_money_account WHERE run_id=p_run_id AND payer=payer_id FOR UPDATE;
  IF NOT FOUND THEN RETURN 'unavailable'; END IF;
  next_value:=(p_payload->>'new_ceiling')::numeric;
  IF current_account.version<>(p_payload->>'expected_version')::bigint OR next_value<=current_account.maximum_usd THEN RETURN 'stale'; END IF;
  SELECT coalesce(sum(CASE WHEN r.status='ended' THEN (SELECT coalesce(sum(m.amount_usd),0) FROM mission_control.money_posting m WHERE m.run_id=a.run_id)
      ELSE a.maximum_usd END),0) INTO committed FROM mission_control.run_money_account a JOIN mission_control.run r ON r.id=a.run_id
      WHERE a.payer=payer_id AND a.run_id<>p_run_id;
  IF next_value+committed>available THEN RETURN 'stale'; END IF;
  SELECT coalesce(sum(amount_usd),0) INTO total_spent FROM mission_control.money_posting WHERE run_id=p_run_id;
  IF next_value<=total_spent THEN RETURN 'stale'; END IF;
  PERFORM 1 FROM mission_control.budget_waiter WHERE run_id=p_run_id AND state='parked' ORDER BY task FOR UPDATE;
  UPDATE mission_control.budget_waiter w SET state=CASE WHEN w.expires_at<=statement_timestamp() THEN 'expired' ELSE 'replaced' END
    WHERE run_id=p_run_id AND state='parked' AND (w.expires_at<=statement_timestamp() OR NOT EXISTS(
      SELECT 1 FROM mission_control.unit u JOIN mission_control.unit_attempt a USING(run_id,address,attempt)
      WHERE u.run_id=w.run_id AND u.address=w.address AND u.attempt=w.attempt AND a.settled_at IS NULL));
  IF jsonb_array_length(selected)>64 OR EXISTS(SELECT 1 FROM jsonb_array_elements(selected) q GROUP BY q->>'task' HAVING count(*)>1)
    OR EXISTS(SELECT 1 FROM jsonb_array_elements(selected) q WHERE NOT EXISTS(
        SELECT 1 FROM mission_control.budget_waiter w WHERE w.run_id=p_run_id AND q=jsonb_build_object(
          'task',w.task,'origin',w.origin,'generation',w.generation,'display_hash',w.display_hash))) THEN RETURN 'stale'; END IF;
  IF (selected='[]' AND EXISTS(SELECT 1 FROM mission_control.budget_waiter WHERE run_id=p_run_id AND state='parked'))
    OR (selected<>'[]' AND NOT EXISTS(SELECT 1 FROM mission_control.budget_waiter w JOIN jsonb_array_elements(selected) q
      ON q->>'task'=w.task::text WHERE w.run_id=p_run_id AND w.state='parked')) THEN RETURN 'stale'; END IF;
  UPDATE mission_control.run_money_account SET version=version+1,maximum_usd=next_value WHERE run_id=p_run_id;
  RETURN 'applied';
END $$;
