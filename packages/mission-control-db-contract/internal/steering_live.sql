CREATE FUNCTION mission_control.steering_live(p_run_id uuid,p_address text,p_attempt integer,p_generation integer) RETURNS boolean
LANGUAGE sql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
  SELECT EXISTS (SELECT 1 FROM mission_control.run r
    JOIN mission_control.unit u ON u.run_id=r.id
    JOIN mission_control.unit_attempt a ON a.run_id=u.run_id AND a.address=u.address AND a.attempt=u.attempt
    WHERE r.id=p_run_id AND r.tenant_id=mission_control.current_tenant() AND r.status='active'
    AND NOT EXISTS(SELECT 1 FROM mission_control.run_prefix_stop f WHERE f.run_id=r.id AND (u.address=f.prefix OR starts_with(u.address,f.prefix||'/')))
    AND u.attempt=p_attempt AND a.settled_at IS NULL AND (
      (u.address=p_address AND (a.sessions->-1->>'session')::integer=p_generation) OR EXISTS (
        SELECT 1 FROM mission_control.subagent_session s WHERE s.run_id=r.id AND s.parent=u.address
          AND s.attempt=p_attempt AND s.session=(a.sessions->-1->>'session')::integer AND s.state IN ('requested','running','waiting_caller')
          AND p_address=s.parent||'/attempt:'||s.attempt||'/session:'||s.session||'/sub:'||s.name
          AND p_generation=coalesce((SELECT max(w.generation) FROM mission_control.subagent_window w WHERE
              (w.run_id,w.parent,w.attempt,w.session,w.name)=(s.run_id,s.parent,s.attempt,s.session,s.name)),1)))
    AND NOT EXISTS(SELECT 1 FROM mission_control.run_journal j WHERE j.run_id=r.id AND j.event_type='run.stop_requested'))
$$;
