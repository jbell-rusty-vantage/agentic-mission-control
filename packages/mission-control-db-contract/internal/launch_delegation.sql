-- Match only a newly sealed top-level run. A revocation takes the same rule lock as a start.
CREATE FUNCTION mission_control.launch_delegation(p_run uuid,p_person uuid,p_actor_chain jsonb,p_authority jsonb)
RETURNS mission_control.launch_policy_rule LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE
  agent_ uuid := (p_actor_chain->-1->>'principal')::uuid;
  rule_ text := 'delegate-' || left(encode(sha256(convert_to(p_person::text || ':' || agent_::text,'UTF8')),'hex'),48);
  grant_ launch_policy_rule%ROWTYPE;
  at_ timestamptz;
BEGIN
  IF jsonb_array_length(p_actor_chain)<>1 OR p_actor_chain->0->>'kind' IS DISTINCT FROM 'agent'
     OR p_authority->>'grant' IS DISTINCT FROM 'scoped'
     OR NOT coalesce(operation_granted_in(p_authority->'operations','launch_start'),false)
    THEN RETURN NULL; END IF;
  SELECT * INTO grant_ FROM launch_policy_rule WHERE tenant_id=current_tenant() AND rule_id=rule_
    AND written_by=p_person AND NOT retired AND effect='permit' AND action='launch'
    AND principals=jsonb_build_array(agent_) AND resource->>'workflow'='new_seals_by_agent'
    AND conditions#>>'{fields,action}'='allow_new_uncapped_paid_runs_for_24_hours'
    FOR UPDATE;
  IF NOT FOUND THEN RETURN NULL; END IF;
  at_:=clock_timestamp();
  IF grant_.written_at>at_ OR at_>=grant_.written_at+interval '24 hours' OR NOT EXISTS (
    SELECT FROM effective_run_configuration c JOIN run r ON r.id=c.run_id AND r.tenant_id=c.tenant_id
    JOIN workflow w ON w.id=c.workflow_id AND w.tenant_id=c.tenant_id
    JOIN approval a ON a.run_id=r.id AND a.tenant_id=r.tenant_id AND a.kind='one_start'
    JOIN audit_row ar ON ar.request_id=a.request_id AND ar.tenant_id=a.tenant_id AND ar.operation='launch_submit'
    JOIN principal p ON p.id=p_person AND p.tenant_id=c.tenant_id AND p.kind='person'
    JOIN principal g ON g.id=agent_ AND g.tenant_id=c.tenant_id AND g.kind='agent'
    WHERE c.tenant_id=current_tenant() AND c.run_id=p_run AND c.sealed_by=p_person AND w.owner_id=p_person
      AND c.sealed_at>=grant_.written_at AND c.sealed_at<=at_ AND r.parent_run_id IS NULL
      AND r.status='pending' AND c.hash=r.configuration_hash AND a.configuration_hash=c.hash
      AND a.state='pending' AND a.answer IS NULL AND a.lapses_at>at_ AND a.opened_by=p_person
      AND ar.inputs->>'workflow_id'=c.workflow_id::text AND ar.inputs->>'lock_hash'=c.lock_hash
      AND ar.subject_id=p_person AND ar.outcome='sealed' AND ar.actor_chain=p_actor_chain
      AND ar.authority->>'grant'='scoped' AND operation_granted_in(ar.authority->'operations','launch_start')
      AND operation_granted_in(ar.authority->'operations','launch_submit')
      AND p.operations @> ARRAY['access_launch_delegation','launch_approve','launch_submit','launch_start']
      AND g.operations @> ARRAY['launch_submit','launch_start'] AND p.revoked_at IS NULL AND g.revoked_at IS NULL
      AND (p.expires_at IS NULL OR p.expires_at>at_) AND (g.expires_at IS NULL OR g.expires_at>at_)
      AND (c.graph::jsonb#>>'{ceilings,run_usd_micros}') IS NULL
      AND NOT jsonb_path_exists(c.graph::jsonb,'$.exports[*].publish[*]')
  ) THEN RETURN NULL; END IF;
  RETURN grant_;
END $$;
