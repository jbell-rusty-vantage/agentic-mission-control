-- 13-transfer-and-outputs, section 8: the exact revision's record, after checking its run and custody use.
-- A line forked at a point reads a revision it inherited through the parent edge, and says so: the parent run
-- and the fork position it was linked at. It holds no producer row of its own.
CREATE FUNCTION mission_control.read_output_revision(p_run_id uuid,p_address text,p_attempt integer,
  p_output text,p_revision integer,p_principal uuid) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE result jsonb;
BEGIN
 SELECT jsonb_build_object('revision_id',r.revision_id,'revision',r.revision,'hash',r.hash,'size',r.size,
   'actor',e.actor,'edited_parent',e.facts->'edited_parent','media_type',r.media_type,'contract_hash',r.contract_hash,'checks',r.checks,'stated',r.stated,
   'submission_position',e.position,'acceptance_position',(SELECT min(j.position) FROM accepted_head_history h
       JOIN run_journal j ON j.run_id=h.run_id AND j.tx=h.decision_tx AND (j.kind='decision' OR j.event_type='output.edited')
       WHERE h.revision_id=r.revision_id),'availability',COALESCE(b.state,'lost'))
   ||CASE WHEN r.run_id=p_run_id THEN '{}'::jsonb ELSE jsonb_build_object('inherited',(
       SELECT jsonb_build_object('run_id',g.source_run,'position',(g.plan#>>'{source,position}')::bigint)
       FROM fork_line l JOIN fork_group g ON g.id=l.group_id WHERE l.run_id=p_run_id)) END
 INTO result FROM output_revision r JOIN entry e ON e.id=r.revision_id
 JOIN effective_run_configuration c ON c.run_id=r.run_id JOIN workflow w ON w.id=c.workflow_id
 JOIN blob_use bu ON bu.tenant_id=r.tenant_id AND bu.holder='entry' AND bu.holder_id=e.id::text AND bu.hash=r.hash
 LEFT JOIN blob b ON b.tenant_id=r.tenant_id AND b.hash=r.hash
 WHERE r.tenant_id=current_tenant() AND (r.run_id=p_run_id OR EXISTS(SELECT 1 FROM accepted_head_history link
     JOIN fork_line l ON l.run_id=link.run_id JOIN fork_group g ON g.id=l.group_id AND g.source_run=r.run_id
     WHERE link.run_id=p_run_id AND link.revision_id=r.revision_id AND link.address=r.address))
   AND r.address=p_address AND r.attempt=p_attempt
   AND r.output=p_output AND r.revision=p_revision AND (record_permitted(p_run_id,p_principal,e.address) OR EXISTS (
     SELECT 1 FROM run_journal j CROSS JOIN LATERAL jsonb_array_elements(j.body->'decisions') d
     WHERE j.tenant_id=r.tenant_id AND j.run_id=r.run_id AND j.kind='decision'
       AND d->>'wait_detail'='checkpoint_review'
       AND d#>'{witness,packet,entries}' @> jsonb_build_array(jsonb_build_object('revision_id',r.revision_id))
       AND review_packet_for(p_run_id,d->>'address',(d#>>'{witness,packet,round}')::integer,p_principal) IS NOT NULL));
 RETURN result;
END
$$;
