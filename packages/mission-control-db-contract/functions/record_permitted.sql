-- Recheck the actual presenting principal on every listing, continuation and opening.
CREATE FUNCTION mission_control.record_permitted(p_run_id uuid,p_reader uuid,p_prefix text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
 SELECT EXISTS (
   SELECT 1 FROM run r JOIN workflow w ON w.id=r.workflow_id
   JOIN effective_run_configuration c ON c.run_id=r.id
   JOIN principal p ON p.id=p_reader AND p.tenant_id=r.tenant_id
   WHERE r.tenant_id=current_tenant() AND r.id=p_run_id AND p.revoked_at IS NULL
     AND (p.expires_at IS NULL OR p.expires_at>now())
     AND (p_reader IN (w.owner_id,c.sealed_by)
          OR EXISTS (SELECT 1 FROM approval a WHERE a.run_id=r.id
                     AND a.answered_by=p_reader AND a.state IN ('approved','used'))
          OR EXISTS (SELECT 1 FROM record_reader_grant g WHERE g.run_id=r.id AND g.reader=p_reader AND g.purpose='live'
                     AND (g.prefix='' OR g.prefix=p_prefix OR starts_with(p_prefix,g.prefix||'/')))))
$$;
