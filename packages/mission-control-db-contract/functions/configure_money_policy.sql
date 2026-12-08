-- A person's own authenticated sponsor policy. No caller can name another payer.
CREATE FUNCTION mission_control.configure_money_policy(p_actor uuid,p_expected bigint,p_maximum text,p_price_ref text,p_rate text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE prior mission_control.sponsor_money_account%ROWTYPE; allocated numeric;
BEGIN
  IF NOT EXISTS(SELECT 1 FROM mission_control.principal WHERE id=p_actor AND tenant_id=mission_control.current_tenant()
      AND kind='person' AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at>now())) THEN RETURN '{"state":"unavailable"}'; END IF;
  IF p_maximum !~ '^(0|[1-9][0-9]{0,10})(\.[0-9]{1,6})?$' OR p_rate !~ '^(0|[1-9][0-9]{0,8})(\.[0-9]{1,8})?$'
     OR length(p_price_ref) NOT BETWEEN 1 AND 128 THEN RETURN '{"state":"invalid"}'; END IF;
  PERFORM pg_advisory_xact_lock(hashtextextended('sponsor:'||p_actor,0));
  SELECT * INTO prior FROM mission_control.sponsor_money_account WHERE tenant_id=mission_control.current_tenant() AND payer=p_actor FOR UPDATE;
  IF FOUND AND prior.maximum_usd=p_maximum::numeric AND prior.price_ref=p_price_ref AND prior.usd_per_token=p_rate::numeric THEN
     RETURN jsonb_build_object('state','configured','version',prior.version);
  END IF;
  IF coalesce(prior.version,0)<>p_expected THEN RETURN '{"state":"MCF02"}'; END IF;
  SELECT coalesce(sum(CASE WHEN r.status='ended' THEN
     (SELECT coalesce(sum(x.amount_usd),0) FROM mission_control.money_posting x WHERE x.run_id=a.run_id)
     ELSE a.maximum_usd END),0) INTO allocated FROM mission_control.run_money_account a JOIN mission_control.run r ON r.id=a.run_id
    WHERE a.payer=p_actor AND a.tenant_id=mission_control.current_tenant();
  IF allocated>p_maximum::numeric OR (prior.price_ref<>p_price_ref AND EXISTS (SELECT FROM mission_control.run_money_account a JOIN mission_control.run r ON r.id=a.run_id WHERE a.payer=p_actor AND r.status<>'ended')) THEN RETURN '{"state":"allocation_in_use"}'; END IF;
  INSERT INTO mission_control.sponsor_money_account(tenant_id,payer,maximum_usd,price_ref,usd_per_token,version)
   VALUES(mission_control.current_tenant(),p_actor,p_maximum::numeric,p_price_ref,p_rate::numeric,p_expected+1)
   ON CONFLICT(tenant_id,payer) DO UPDATE SET maximum_usd=excluded.maximum_usd,price_ref=excluded.price_ref,
     usd_per_token=excluded.usd_per_token,version=excluded.version;
  RETURN jsonb_build_object('state','configured','version',p_expected+1);
END $$;
