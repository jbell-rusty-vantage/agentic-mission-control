-- Installation only. Renewal still requires an exact match. No old seal is amended.
CREATE FUNCTION mission_control.enable_agent_subscription(p_tenant uuid,p_sponsor uuid,p_agent uuid,p_before text[]) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE
  sponsor_ principal%ROWTYPE;
  agent_ principal%ROWTYPE;
  next_ text[];
BEGIN
  SELECT * INTO sponsor_ FROM principal WHERE tenant_id=p_tenant AND id=p_sponsor
    AND kind='person' AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at>now())
    AND 'run_subscription'=ANY(operations) AND EXISTS (
      SELECT FROM person_passkey WHERE tenant_id=p_tenant AND person=p_sponsor) FOR SHARE;
  IF NOT FOUND THEN RETURN 'unavailable'; END IF;
  SELECT * INTO agent_ FROM principal WHERE tenant_id=p_tenant AND id=p_agent AND kind='agent'
    AND issuer=sponsor_.issuer AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at>now())
    AND written_by='installer' AND 'launch_submit'=ANY(operations)
    AND operations <@ sponsor_.operations AND catalog_items <@ sponsor_.catalog_items FOR UPDATE;
  IF NOT FOUND OR p_before IS NULL OR 'run_subscription'=ANY(p_before)
    OR array_position(p_before,NULL) IS NOT NULL THEN RETURN 'unavailable'; END IF;
  SELECT array_agg(op ORDER BY op COLLATE "C") INTO next_
    FROM unnest(array_append(p_before,'run_subscription')) op;
  IF agent_.operations=next_ THEN RETURN 'unchanged'; END IF;
  IF agent_.operations<>p_before THEN RETURN 'conflict'; END IF;
  UPDATE principal SET operations=next_ WHERE tenant_id=p_tenant AND id=p_agent;
  INSERT INTO agent_subscription_revision(tenant_id,agent,sponsor,prior_operations,new_operations)
    VALUES(p_tenant,p_agent,p_sponsor,p_before,next_);
  RETURN 'updated';
END $$;
