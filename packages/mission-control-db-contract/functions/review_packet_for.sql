-- 14 §5.2. Reauthorize each access to a particular immutable round.
CREATE FUNCTION mission_control.review_packet_for(p_run uuid,p_address text,p_round integer,p_actor uuid)
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
BEGIN
 RETURN (SELECT d->'witness' FROM mission_control.run_journal j
 CROSS JOIN LATERAL jsonb_array_elements(j.body->'decisions') d
 CROSS JOIN LATERAL (SELECT d#>'{witness,packet}' packet) display
 JOIN mission_control.run r ON r.id=p_run AND r.tenant_id=mission_control.current_tenant()
 JOIN mission_control.workflow w ON w.id=r.workflow_id AND w.tenant_id=r.tenant_id
 JOIN mission_control.principal owner_ ON owner_.id=w.owner_id
 JOIN mission_control.principal p ON p.id=p_actor AND p.tenant_id=r.tenant_id AND p.kind='person'
 WHERE j.run_id=r.id AND j.tenant_id=r.tenant_id AND j.kind='decision' AND j.scheduler IN ('scheduler@3','scheduler@4')
 AND d->>'address'=p_address AND d->>'wait_detail'='checkpoint_review' AND packet->'round'=to_jsonb(p_round)
 AND p.revoked_at IS NULL AND (p.expires_at IS NULL OR p.expires_at>now())
 AND (packet->'second_person'<>'true'::jsonb OR p.id<>r.sponsor_id)
 AND ((packet->'reviewers'='[]'::jsonb AND p.id=w.owner_id) OR
      (p.issuer=owner_.issuer AND EXISTS(SELECT 1 FROM jsonb_array_elements_text(packet->'reviewers') n
         WHERE lower(n)=lower(p.issuer_subject))
         AND mission_control.workflow_person_right(w.id,p.id,'review')))
 ORDER BY j.position DESC LIMIT 1);
END
$$;
