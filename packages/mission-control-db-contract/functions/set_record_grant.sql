-- The person who owns or approved the source selects an existing principal in the same tenant.
CREATE FUNCTION mission_control.set_record_grant(p_run_id uuid,p_person uuid,p_reader uuid,p_prefix text,p_enabled boolean,p_purpose text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
BEGIN
 IF p_purpose NOT IN ('archive','live') OR NOT EXISTS (
   SELECT 1 FROM run r JOIN workflow w ON w.id=r.workflow_id
   JOIN principal p ON p.id=p_person AND p.tenant_id=r.tenant_id
   JOIN principal target ON target.id=p_reader AND target.tenant_id=p.tenant_id
   WHERE r.id=p_run_id AND r.tenant_id=current_tenant() AND p.kind='person' AND (p_purpose='live' OR (r.status='ended' AND p_prefix=''))
     AND p.revoked_at IS NULL AND (p.expires_at IS NULL OR p.expires_at>now())
     AND (w.owner_id=p_person OR EXISTS (SELECT 1 FROM approval a WHERE a.run_id=r.id
          AND a.answered_by=p_person AND a.state IN ('approved','used'))))
 THEN RETURN NULL; END IF;
 IF p_enabled THEN
   INSERT INTO record_reader_grant(tenant_id,run_id,reader,prefix,purpose,granted_by)
     VALUES(current_tenant(),p_run_id,p_reader,p_prefix,p_purpose,p_person) ON CONFLICT DO NOTHING;
 ELSE
   DELETE FROM record_reader_grant WHERE run_id=p_run_id AND reader=p_reader AND prefix=p_prefix AND purpose=p_purpose;
 END IF;
 RETURN jsonb_build_object('state',CASE WHEN p_enabled THEN 'granted' ELSE 'revoked' END,
   'run_id',p_run_id,'reader',p_reader,'prefix',p_prefix,'purpose',p_purpose);
END $$;
