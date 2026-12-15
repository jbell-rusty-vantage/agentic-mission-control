-- Explicit offline upgrade for an established submitter. Never mutate operations or old locks.
CREATE FUNCTION mission_control.extend_agent_catalog(p_tenant uuid,p_sponsor uuid,p_agent uuid,p_before text[],p_after text[]) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE
  sponsor_ principal%ROWTYPE;
  prior_ text[];
BEGIN
  SELECT * INTO sponsor_ FROM principal WHERE tenant_id=p_tenant AND id=p_sponsor
    AND kind='person' AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at>now())
    AND catalog_items IS NOT NULL AND EXISTS (
      SELECT FROM person_passkey WHERE tenant_id=p_tenant AND person=p_sponsor)
    AND EXISTS (SELECT FROM agent_subscription_revision
      WHERE tenant_id=p_tenant AND sponsor=p_sponsor AND agent=p_agent) FOR SHARE;
  IF NOT FOUND OR p_before IS NULL OR p_after IS NULL OR cardinality(p_after)>128
    OR NOT p_before <@ p_after OR NOT p_after <@ sponsor_.catalog_items
    OR p_after IS DISTINCT FROM ARRAY(SELECT DISTINCT item COLLATE "C" FROM unnest(p_after) item ORDER BY 1)
    OR EXISTS (SELECT FROM unnest(p_after) item WHERE item IS NULL OR
      (NOT item=ANY(p_before) AND item !~ '^(skill|agent_profile):[a-z0-9][a-z0-9_-]{0,127}$'))
  THEN RETURN 'unavailable'; END IF;
  SELECT catalog_items INTO prior_ FROM principal WHERE tenant_id=p_tenant AND id=p_agent
    AND kind='agent' AND issuer=sponsor_.issuer AND written_by='installer'
    AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at>now())
    AND operations <@ sponsor_.operations AND 'launch_submit'=ANY(operations) FOR UPDATE;
  IF NOT FOUND OR prior_ IS NULL THEN RETURN 'unavailable'; END IF;
  IF prior_=p_after THEN RETURN 'unchanged'; END IF;
  IF prior_<>p_before THEN RETURN 'conflict'; END IF;
  UPDATE principal SET catalog_items=p_after WHERE id=p_agent AND tenant_id=p_tenant;
  INSERT INTO agent_catalog_revision(tenant_id,agent,sponsor,old_items,new_items)
    VALUES(p_tenant,p_agent,p_sponsor,prior_,p_after);
  RETURN 'updated';
END $$;
