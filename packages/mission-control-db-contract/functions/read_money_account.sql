-- A sponsor may reopen its own pinned run price and posted receipts at a fixed watermark.
CREATE FUNCTION mission_control.read_money_account(p_run_id uuid,p_actor uuid,p_operation text,p_after bigint,p_through bigint)
RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
 WITH account AS (
   SELECT a.*,s.maximum_usd AS sponsor_maximum, s.maximum_usd - COALESCE((SELECT SUM(CASE WHEN r.status='ended' THEN
       (SELECT coalesce(sum(p.amount_usd),0) FROM mission_control.money_posting p WHERE p.run_id=acc.run_id)
       ELSE acc.maximum_usd END) FROM mission_control.run_money_account acc JOIN mission_control.run r ON r.id=acc.run_id
       WHERE acc.tenant_id=a.tenant_id AND acc.payer=a.payer),0) AS sponsor_available, COALESCE(p_through,s.posting_watermark) AS through_,
     s.posting_watermark,price.price_ref,price.policy_version,price.usd_per_token
   FROM mission_control.run_money_account a
   JOIN mission_control.sponsor_money_account s USING(tenant_id,payer)
   JOIN mission_control.run_money_price price USING(tenant_id,run_id,payer)
   JOIN mission_control.principal person ON person.tenant_id=a.tenant_id AND person.id=p_actor
   WHERE a.tenant_id=mission_control.current_tenant() AND a.run_id=p_run_id AND mission_control.budget_authorized(p_run_id,p_actor,p_operation)
     AND person.kind='person' AND person.revoked_at IS NULL AND (person.expires_at IS NULL OR person.expires_at>now())
     AND p_after>=0 AND (p_through IS NULL OR p_through BETWEEN p_after AND s.posting_watermark)
 ), rows_ AS (
   SELECT p.source,p.receipt,p.unit_address,p.attempt,p.position,p.watermark,p.price_ref,
     p.quantity::text AS quantity,p.amount_usd::text AS amount_usd FROM account a
   JOIN mission_control.money_posting p USING(tenant_id,payer,run_id)
   WHERE p.watermark>p_after AND p.watermark<=a.through_ ORDER BY p.watermark LIMIT 100
 )
 SELECT coalesce((SELECT jsonb_build_object('state','found','run_id',a.run_id,'payer',a.payer,
   'maximum_usd',a.maximum_usd::text,'version',a.version,'sponsor_maximum_usd',a.sponsor_maximum::text,'sponsor_available_usd',a.sponsor_available::text,
   'through',a.through_,'price_ref',a.price_ref,'policy_version',a.policy_version,'usd_per_token',a.usd_per_token::text,
   'amount_usd',(SELECT coalesce(sum(p.amount_usd),0)::text FROM mission_control.money_posting p
     WHERE p.tenant_id=a.tenant_id AND p.run_id=a.run_id AND p.watermark<=a.through_),
   'waiters',(SELECT coalesce(jsonb_agg(to_jsonb(holds) ORDER BY holds.opened),'[]'::jsonb) FROM
      (SELECT w.state,w.opened,w.wake,w.consumed,w.display,w.signed_request,jsonb_build_object(
       'task',w.task,'origin',w.origin,'generation',w.generation,'display_hash',w.display_hash) AS selector
       FROM mission_control.budget_waiter w WHERE w.run_id=a.run_id ORDER BY (w.state='parked') DESC,w.opened DESC LIMIT 64) holds),
   'postings',(SELECT coalesce(jsonb_agg(to_jsonb(r) ORDER BY r.watermark),'[]'::jsonb) FROM rows_ r))
   FROM account a),'{"state":"unavailable"}'::jsonb);
$$;
