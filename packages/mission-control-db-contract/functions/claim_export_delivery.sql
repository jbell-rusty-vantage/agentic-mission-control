-- Lease one sealed destination. A lease timeout always counts as recovery.
CREATE FUNCTION mission_control.claim_export_delivery(p_target text,p_pin text,p_claim uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE chosen_ bigint; recovering_ boolean;
BEGIN
 SELECT d.selection,(d.claim_id IS NOT NULL OR d.state='reconciling') INTO chosen_,recovering_
 FROM export_delivery d JOIN export_selection s ON s.seq=d.selection
 WHERE d.tenant_id=current_tenant() AND s.target=p_target AND s.pin=p_pin
 AND d.state IN ('pending','reconciling') AND d.retry_at<=clock_timestamp()
 ORDER BY d.retry_at,d.selection LIMIT 1 FOR UPDATE OF d SKIP LOCKED;
 IF NOT FOUND THEN RETURN NULL; END IF;
 UPDATE export_delivery SET claim_id=p_claim,retry_at=clock_timestamp()+interval '90 seconds' WHERE selection=chosen_;
 RETURN (SELECT jsonb_build_object('key',d.key,'run',s.run_id,'workflow',s.workflow_id,'export',s.export_name,
   'target',s.target,'pin',s.pin,'sponsor',s.sponsor_id,'revision_id',v.revision_id,'address',v.address,
   'attempt',v.attempt,'output',v.output,'hash',v.hash,'size',v.size,'media_type',v.media_type,
   'candidate_revision_id',o.revision_id,'candidate_receipt',oc.receipt,'candidate_key',oc.registration_key,
   'stated',o.stated,'claims',CASE WHEN c.revision_id IS NOT NULL THEN jsonb_build_object(
     'revision_id',c.revision_id,'address',c.address,'output',c.output,'hash',c.hash,'size',c.size,
     'media_type',c.media_type) END,'guards',s.guards,'terminal_position',s.terminal_position,'recovery',recovering_)
 FROM export_delivery d JOIN export_selection s ON s.seq=d.selection
 JOIN output_revision v ON v.revision_id=s.revision_id JOIN output_revision o ON o.revision_id=s.origin_revision_id
 LEFT JOIN output_revision c ON c.revision_id=s.claims_id
 LEFT JOIN output_candidate oc ON oc.revision_id=o.revision_id AND oc.target=oc.intent->>'target' AND oc.state='registered'
 WHERE d.selection=chosen_);
END $$;
