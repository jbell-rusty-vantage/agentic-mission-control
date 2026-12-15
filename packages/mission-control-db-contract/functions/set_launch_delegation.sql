-- Change only the signing sponsor's delegation. An act is immutable, idempotent and version fenced.
CREATE FUNCTION mission_control.set_launch_delegation(p_person uuid,p_act uuid,p_key uuid,p_operation text,p_fields jsonb)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE
  tenant_ uuid := current_tenant();
  agent_ uuid := (p_fields->>'agent')::uuid;
  rule_ text := 'delegate-' || left(encode(sha256(convert_to(p_person::text || ':' || agent_::text,'UTF8')),'hex'),48);
  prior_ launch_policy_rule%ROWTYPE;
  started_ timestamptz;
  expires_ timestamptz;
  enabling_ boolean := p_fields->>'action'='allow_new_uncapped_paid_runs_for_24_hours';
  version_ integer;
  result_ jsonb;
BEGIN
  IF p_operation IS DISTINCT FROM 'access_launch_delegation' OR agent_ IS NULL OR
     (p_fields->>'action') NOT IN ('allow_new_uncapped_paid_runs_for_24_hours','revoke') OR
     enabling_ IS NULL OR jsonb_typeof(p_fields->'expected_version') IS DISTINCT FROM 'number' OR
     NOT EXISTS (SELECT FROM person_page_act a
       JOIN person_passkey k ON k.id=a.passkey AND k.person=a.person AND k.tenant_id=a.tenant_id
       JOIN principal p ON p.id=a.person AND p.tenant_id=a.tenant_id
       WHERE a.tenant_id=tenant_ AND a.id=p_act AND a.person=p_person AND a.passkey=p_key
         AND a.operation=p_operation AND a.fields=p_fields AND a.expires_at>clock_timestamp()
         AND p.kind='person' AND p.revoked_at IS NULL AND (p.expires_at IS NULL OR p.expires_at>clock_timestamp())
         AND p_operation=ANY(p.operations) AND (NOT enabling_ OR
           (a.creator=agent_ AND p.operations @> ARRAY['launch_approve','launch_submit','launch_start'])))
    THEN RETURN NULL; END IF;
  PERFORM pg_advisory_xact_lock(hashtextextended(rule_,0));
  SELECT conditions->'receipt' INTO result_ FROM launch_policy_rule
   WHERE tenant_id=tenant_ AND rule_id=rule_ AND written_by=p_person AND conditions->>'act'=p_act::text;
  IF FOUND THEN RETURN result_; END IF;
  SELECT * INTO prior_ FROM launch_policy_rule WHERE tenant_id=tenant_ AND rule_id=rule_
    ORDER BY version DESC LIMIT 1 FOR UPDATE;
  version_:=coalesce(prior_.version,0)+1;
  IF (p_fields->>'expected_version')::integer IS DISTINCT FROM version_-1 OR
     (NOT enabling_ AND (prior_.effect IS DISTINCT FROM 'permit' OR prior_.retired))
    THEN RETURN '{"state":"conflict"}'::jsonb; END IF;
  IF NOT EXISTS (SELECT FROM principal WHERE tenant_id=tenant_ AND id=agent_ AND kind='agent'
    AND issuer_subject='agent:'||(p_fields->>'agent_name') AND (NOT enabling_ OR
      (revoked_at IS NULL AND (expires_at IS NULL OR expires_at>clock_timestamp())
       AND operations @> ARRAY['launch_submit','launch_start','access_request']))) THEN RETURN NULL; END IF;
  started_:=clock_timestamp();
  expires_:=CASE WHEN enabling_ THEN started_+interval '24 hours' ELSE started_ END;
  result_:=jsonb_build_object('state',CASE WHEN enabling_ THEN 'enabled' ELSE 'revoked' END,
    'rule_id',rule_,'version',version_,'agent',agent_,'sponsor',p_person,'signed_at',started_,'expires_at',expires_);
  UPDATE launch_policy_rule SET retired=true WHERE tenant_id=tenant_ AND rule_id=rule_ AND NOT retired;
  INSERT INTO launch_policy_rule(tenant_id,rule_id,version,effect,principals,action,resource,conditions,written_by,written_at)
    VALUES(tenant_,rule_,version_,CASE WHEN enabling_ THEN 'permit' ELSE 'deny' END,
      jsonb_build_array(agent_),'launch','{"workflow":"new_seals_by_agent","versions":[null,null]}'::jsonb,
      jsonb_build_object('act',p_act,'receipt',result_,'fields',p_fields),p_person,started_);
  RETURN result_;
END $$;
