-- Historical 1.6.13-16 callable ABI. Chapter 14 now uses the read_task_round named read.
CREATE FUNCTION mission_control.read_review_packet(p_run_id uuid,p_address text,p_round integer,p_actor uuid)
RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
 SELECT decision->'witness' FROM mission_control.run_journal j
 CROSS JOIN LATERAL jsonb_array_elements(j.body->'decisions') decision
 JOIN mission_control.run r ON r.id=j.run_id
 JOIN mission_control.effective_run_configuration c ON c.run_id=r.id
 JOIN mission_control.workflow w ON w.id=c.workflow_id AND w.tenant_id=r.tenant_id
 JOIN mission_control.principal p ON p.id=w.owner_id AND p.tenant_id=r.tenant_id
 WHERE j.tenant_id=current_tenant() AND r.tenant_id=j.tenant_id AND j.run_id=p_run_id
 AND j.kind='decision' AND j.scheduler IN ('scheduler@3','scheduler@4') AND p.id=p_actor AND p.kind='person'
 AND p.revoked_at IS NULL AND (p.expires_at IS NULL OR p.expires_at>now())
 AND decision->>'address'=p_address AND decision->>'wait_detail'='checkpoint_review'
 AND decision#>'{witness,packet,round}'=to_jsonb(p_round)
 AND decision#>'{witness,packet,reviewers}'='[]'::jsonb
 AND decision#>'{witness,packet,second_person}'='false'::jsonb
 ORDER BY j.position DESC LIMIT 1
$$;
