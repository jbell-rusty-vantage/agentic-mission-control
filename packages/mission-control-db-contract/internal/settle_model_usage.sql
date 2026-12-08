-- 15 §8. The record's close and the original payer's usage receipt commit together.
CREATE FUNCTION mission_control.settle_model_usage(p_run uuid,p_first bigint,p_count integer) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE rate_ mission_control.run_money_price%ROWTYPE; row_ record; mark_ bigint;
BEGIN
  SELECT * INTO rate_ FROM mission_control.run_money_price WHERE run_id=p_run AND tenant_id=mission_control.current_tenant();
  IF NOT FOUND THEN RETURN; END IF;
  FOR row_ IN SELECT e.id,e.unit_address,e.attempt,c.position,
       (e.facts->>'input_tokens')::bigint+(e.facts->>'output_tokens')::bigint tokens
    FROM mission_control.record_change c JOIN mission_control.entry e
      ON e.tenant_id=c.tenant_id AND e.id=c.entry_id
    WHERE c.run_id=p_run AND c.tenant_id=rate_.tenant_id AND c.position>=p_first AND c.position<p_first+p_count
      AND c.descriptor->>'kind'='model_call' AND c.descriptor->>'state'='closed'
      AND e.facts->>'usage_observed'='true' ORDER BY c.position
  LOOP
    SELECT posting_watermark+1 INTO mark_ FROM mission_control.sponsor_money_account
      WHERE tenant_id=rate_.tenant_id AND payer=rate_.payer FOR UPDATE;
    INSERT INTO mission_control.money_posting(tenant_id,payer,run_id,source,receipt,unit_address,
      attempt,position,watermark,price_ref,quantity,amount_usd) VALUES(rate_.tenant_id,rate_.payer,p_run,
      'model',row_.id::text,row_.unit_address,row_.attempt,row_.position,mark_,rate_.price_ref,
      row_.tokens,row_.tokens*rate_.usd_per_token)
      ON CONFLICT(tenant_id,payer,source,receipt) DO NOTHING;
    IF FOUND THEN UPDATE mission_control.sponsor_money_account SET posting_watermark=mark_
      WHERE tenant_id=rate_.tenant_id AND payer=rate_.payer; END IF;
  END LOOP;
  FOR row_ IN SELECT e.unit_address,e.attempt,c.position,e.facts->'external_usage' u
    FROM mission_control.record_change c JOIN mission_control.entry e ON e.tenant_id=c.tenant_id AND e.id=c.entry_id
    WHERE c.run_id=p_run AND c.tenant_id=rate_.tenant_id AND c.position>=p_first AND c.position<p_first+p_count
      AND c.descriptor->>'kind'='tool_call' AND c.descriptor->>'state'='closed'
      AND e.facts->>'status'='ok' AND e.facts ? 'external_usage' ORDER BY c.position
  LOOP
    SELECT posting_watermark+1 INTO mark_ FROM mission_control.sponsor_money_account
      WHERE tenant_id=rate_.tenant_id AND payer=rate_.payer FOR UPDATE;
    INSERT INTO mission_control.money_posting(tenant_id,payer,run_id,source,receipt,unit_address,
      attempt,position,watermark,price_ref,quantity,amount_usd) VALUES(rate_.tenant_id,rate_.payer,p_run,
      'external:'||(row_.u->>'service'),row_.u->>'receipt',row_.unit_address,row_.attempt,row_.position,mark_,
      row_.u->>'price_ref',(row_.u->>'quantity')::numeric,(row_.u->>'quantity')::numeric*(row_.u->>'usd_per_unit')::numeric)
      ON CONFLICT(tenant_id,payer,source,receipt) DO NOTHING;
    IF FOUND THEN UPDATE mission_control.sponsor_money_account SET posting_watermark=mark_
      WHERE tenant_id=rate_.tenant_id AND payer=rate_.payer;
    ELSIF NOT EXISTS (SELECT 1 FROM mission_control.money_posting WHERE tenant_id=rate_.tenant_id AND payer=rate_.payer
      AND source='external:'||(row_.u->>'service') AND receipt=row_.u->>'receipt' AND price_ref=row_.u->>'price_ref'
      AND quantity=(row_.u->>'quantity')::numeric AND amount_usd=quantity*(row_.u->>'usd_per_unit')::numeric)
      THEN RAISE EXCEPTION 'supplier receipt conflicts with recorded usage'; END IF;
  END LOOP;
END
$$;
