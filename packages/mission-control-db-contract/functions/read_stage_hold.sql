-- 14 section 5.3: present the current versioned terminal request only to the designated reviewer.
CREATE FUNCTION mission_control.read_stage_hold(p_run_id uuid,p_address text,p_attempt integer,p_actor uuid)
RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
 SELECT coalesce((SELECT jsonb_build_object('state',CASE WHEN s.answer_ref IS NULL THEN 'pending' ELSE 'answered' END,
     'request_ref',s.request_ref,'version',s.version,'question',s.question,'choices',s.choices,
     'attempt',s.attempt,'address',s.address,'answer_ref',s.answer_ref,'position',s.position)
   FROM mission_control.stage_request s JOIN mission_control.principal p ON p.id=s.reviewer AND p.tenant_id=s.tenant_id
   WHERE s.tenant_id=mission_control.current_tenant() AND s.run_id=p_run_id AND s.address=p_address
     AND s.attempt=p_attempt AND s.reviewer=p_actor AND s.request_kind='terminal_hold'
     AND NOT EXISTS(SELECT 1 FROM mission_control.run_journal j
          WHERE j.tenant_id=s.tenant_id AND j.run_id=s.run_id AND j.event_type='agent.retry_requested'
          AND j.body->'ids'->>'superseded_request'=s.request_ref::text)
     AND p.kind='person' AND p.revoked_at IS NULL AND (p.expires_at IS NULL OR p.expires_at>now())),
   '{"state":"unavailable"}'::jsonb)
$$;
