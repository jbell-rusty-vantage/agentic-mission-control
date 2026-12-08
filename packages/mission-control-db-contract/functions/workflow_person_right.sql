CREATE FUNCTION mission_control.workflow_person_right(p_workflow_id uuid,p_principal uuid,p_right text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
 SELECT EXISTS(SELECT 1 FROM workflow w JOIN principal p ON w.tenant_id=p.tenant_id
    WHERE w.tenant_id=current_tenant() AND w.id=p_workflow_id AND p.id=p_principal AND p.kind='person'
    AND p.revoked_at IS NULL AND (p.expires_at IS NULL OR p.expires_at>now())
    AND (p.id=w.owner_id OR EXISTS(SELECT 1 FROM workflow_right g WHERE g.workflow_id=w.id
         AND g.person=p.id AND g.right_name=p_right)))
$$;
