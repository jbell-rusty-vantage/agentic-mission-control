-- Allocate a sealed run ceiling under the actual launch payer's policy.
CREATE FUNCTION mission_control.open_run_money(p_run_id uuid,p_payer uuid,p_micros bigint) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE maximum numeric; committed numeric;
BEGIN
  IF p_micros IS NULL THEN RETURN; END IF;
  SELECT maximum_usd INTO maximum FROM mission_control.sponsor_money_account WHERE tenant_id=mission_control.current_tenant() AND payer=p_payer FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='MC599', MESSAGE='sponsor_policy_missing'; END IF;
  SELECT coalesce(sum(CASE WHEN r.status='ended' THEN (
      SELECT coalesce(sum(m.amount_usd),0) FROM mission_control.money_posting m WHERE m.run_id=a.run_id) ELSE a.maximum_usd END),0)
     INTO committed FROM mission_control.run_money_account a JOIN mission_control.run r ON r.id=a.run_id WHERE a.payer=p_payer;
  IF committed+p_micros/1000000.0>maximum THEN RAISE EXCEPTION USING ERRCODE='MC599',MESSAGE='sponsor_allocation_refused'; END IF;
  INSERT INTO mission_control.run_money_account VALUES(mission_control.current_tenant(),p_run_id,p_payer,p_micros/1000000.0,1);
  INSERT INTO mission_control.run_money_price(tenant_id,run_id,payer,policy_version,price_ref,usd_per_token)
    SELECT tenant_id,p_run_id,payer,version,price_ref,usd_per_token FROM mission_control.sponsor_money_account
    WHERE tenant_id=mission_control.current_tenant() AND payer=p_payer;
END $$;
