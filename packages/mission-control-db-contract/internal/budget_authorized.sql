CREATE FUNCTION mission_control.budget_authorized(p_run_id uuid,p_actor uuid,p_operation text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
  SELECT EXISTS(SELECT 1 FROM mission_control.run_money_account a
    JOIN mission_control.principal p ON p.id=p_actor AND p.tenant_id=a.tenant_id
    JOIN mission_control.effective_run_configuration c USING(run_id)
    JOIN mission_control.workflow w ON w.id=c.workflow_id
    WHERE a.run_id=p_run_id AND a.tenant_id=mission_control.current_tenant() AND p.kind='person'
      AND p.revoked_at IS NULL AND (p.expires_at IS NULL OR p.expires_at>now())
      AND (p.operations IS NULL OR p_operation=ANY(p.operations)) AND
      (p.id IN (w.owner_id,a.payer) OR EXISTS(SELECT 1 FROM mission_control.launch_decision d
       JOIN mission_control.approval ap ON ap.id=d.approval_id AND ap.tenant_id=d.tenant_id
       WHERE d.run_id=a.run_id AND ap.answer='yes' AND ap.answered_by=p_actor AND ap.state IN ('used','active'))))
$$;
