-- Hold the authorization, grant and original claim until the destination observation commits.
CREATE FUNCTION mission_control.fence_export_delivery(p_key uuid,p_claim uuid) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE run_ uuid;
BEGIN
 SELECT s.run_id INTO run_ FROM export_delivery d JOIN export_selection s ON s.seq=d.selection
 JOIN run r ON r.id=s.run_id AND r.status='ended' AND r.accepted
 JOIN launch_decision l ON l.run_id=r.id AND l.kind='person' AND l.sponsor_id=s.sponsor_id
 JOIN approval a ON a.id=l.approval_id AND a.run_id=r.id AND a.kind='one_start' AND a.state='used'
   AND a.configuration_hash=r.configuration_hash
 JOIN principal p ON p.id=s.sponsor_id AND p.kind='person' AND p.revoked_at IS NULL
   AND (p.expires_at IS NULL OR p.expires_at>clock_timestamp())
 JOIN catalog_item i ON i.tenant_id=s.tenant_id AND i.ref=s.effect AND i.hash=s.effect_hash
   AND i.state='active' AND i.runnable AND i.admitted
 WHERE d.tenant_id=current_tenant() AND d.key=p_key AND d.claim_id=p_claim
   AND d.state IN ('pending','reconciling') AND d.retry_at>clock_timestamp()
   AND catalog_item_granted(s.tenant_id,p.id,i.kind,i.item)
 FOR UPDATE OF d FOR SHARE OF p,i,r,l,a;
 IF NOT FOUND THEN RETURN false; END IF;
 RETURN selected_effect_line(run_);
END $$;
