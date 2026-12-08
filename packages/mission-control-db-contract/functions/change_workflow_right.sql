CREATE FUNCTION mission_control.change_workflow_right(p_workflow_id uuid,p_actor uuid,p_person uuid,p_right text,p_enable boolean) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
BEGIN
 IF NOT EXISTS(SELECT 1 FROM workflow w JOIN principal p ON p.id=p_person AND p.tenant_id=w.tenant_id
   WHERE w.id=p_workflow_id AND w.tenant_id=current_tenant() AND w.owner_id=p_actor AND p.kind='person' AND p.revoked_at IS NULL)
 THEN RETURN NULL; END IF;
 IF p_enable THEN INSERT INTO workflow_right(tenant_id,workflow_id,person,right_name,granted_by)
     VALUES(current_tenant(),p_workflow_id,p_person,p_right,p_actor) ON CONFLICT DO NOTHING;
 ELSE DELETE FROM workflow_right WHERE workflow_id=p_workflow_id AND person=p_person AND right_name=p_right; END IF;
 RETURN jsonb_build_object('state',CASE WHEN p_enable THEN 'granted' ELSE 'revoked' END,'workflow',p_workflow_id,'person',p_person,'right',p_right);
END $$;
