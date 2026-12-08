-- Load only the named unit's current child exchange in an active parent session.
CREATE FUNCTION mission_control.read_child_exchange(
  p_run_id uuid,p_parent text,p_attempt integer,p_session integer,p_name text,p_exchange integer
) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
  SELECT jsonb_build_object('name',s.name,'thread_id',coalesce(window_.thread_id,s.thread_id),'generation',coalesce(window_.generation,1),
    'summary_hash',window_.summary_hash,'source_exchange',window_.source_exchange,'plan_hash',a.plan_hash,'profile',s.profile,
    'profile_hash',s.profile_hash,'path',s.path,'state',s.state,'exchange',s.exchange,
    'request_hash',x.request_hash,'reply_kind',x.reply_kind,'reply_hash',x.reply_hash,
    'configuration_hash',a.configuration_hash)
  FROM mission_control.subagent_session s
  JOIN mission_control.subagent_exchange x ON
    (x.run_id,x.parent,x.attempt,x.session,x.name,x.number)=(s.run_id,s.parent,s.attempt,s.session,s.name,p_exchange)
  JOIN mission_control.unit_attempt a ON (a.run_id,a.address,a.attempt)=(s.run_id,s.parent,s.attempt)
  LEFT JOIN LATERAL (SELECT w.* FROM mission_control.subagent_window w WHERE
    (w.run_id,w.parent,w.attempt,w.session,w.name)=(s.run_id,s.parent,s.attempt,s.session,s.name)
    ORDER BY w.generation DESC LIMIT 1) window_ ON true
  WHERE s.tenant_id=mission_control.current_tenant()
    AND (s.run_id,s.parent,s.attempt,s.session,s.name)=(p_run_id,p_parent,p_attempt,p_session,p_name)
    AND mission_control.steering_live(p_run_id,p_parent,p_attempt,p_session)
$$;
