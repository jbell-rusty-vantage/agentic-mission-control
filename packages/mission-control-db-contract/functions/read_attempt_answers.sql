-- 13 §5.3: only ordered, authenticated answer refs to this exact unit and attempt.
CREATE FUNCTION mission_control.read_attempt_answers(p_run_id uuid,p_address text,p_attempt integer)
RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
 SELECT coalesce(jsonb_agg(jsonb_build_object('request_ref',request_ref,'answer_ref',answer_ref,'position',position,
   'attachments','[]'::jsonb) ORDER BY position),'[]'::jsonb) FROM mission_control.stage_request
 WHERE tenant_id=mission_control.current_tenant() AND run_id=p_run_id AND address=p_address AND attempt=p_attempt AND answer_ref IS NOT NULL
$$;
