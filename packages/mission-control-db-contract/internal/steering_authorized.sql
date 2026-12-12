-- Authority is derived from this run's actual submitter or person sponsor and operation grant.
CREATE FUNCTION mission_control.steering_authorized(p_run_id uuid,p_actor uuid,p_operation text) RETURNS boolean
LANGUAGE sql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
  SELECT EXISTS (SELECT 1 FROM mission_control.run r
    JOIN mission_control.effective_run_configuration c ON c.run_id=r.id
    JOIN mission_control.principal p ON p.id=p_actor AND p.tenant_id=r.tenant_id
    WHERE r.id=p_run_id AND r.tenant_id=mission_control.current_tenant()
      AND p.revoked_at IS NULL AND (p.expires_at IS NULL OR p.expires_at>now())
      AND (p.operations IS NULL OR p_operation=ANY(p.operations))
      AND ((p.kind='person' AND (p.id=r.sponsor_id OR EXISTS (SELECT 1 FROM mission_control.workflow_right g
             WHERE g.tenant_id=r.tenant_id AND g.workflow_id=c.workflow_id AND g.person=p.id AND g.right_name='steer'))) OR
           (p.kind='agent' AND p.operations IS NOT NULL AND EXISTS (
              SELECT 1 FROM mission_control.approval ap JOIN mission_control.audit_row ar
                ON ar.tenant_id=ap.tenant_id AND ar.request_id=ap.request_id
              WHERE ap.run_id=r.id AND ap.kind='one_start' AND ar.outcome='sealed'
                AND ar.actor_chain->-1->>'principal'=p.id::text AND ar.subject_id=c.sealed_by
                AND ar.authority->>'grant'='scoped' AND mission_control.operation_granted_in(ar.authority->'operations', p_operation)))))
$$;
