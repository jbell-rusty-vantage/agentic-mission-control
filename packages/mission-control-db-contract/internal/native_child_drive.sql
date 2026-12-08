-- Native SDK tasks share their parent's inline driver. The separately driven broker can rotate its own thread.
CREATE FUNCTION mission_control.native_child_drive(p_run_id uuid,p_address text,p_attempt integer) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
  SELECT EXISTS(SELECT 1 FROM mission_control.subagent_session s
     WHERE s.tenant_id=current_tenant() AND s.run_id=p_run_id AND s.attempt=p_attempt AND s.path='native'
       AND p_address=s.parent||'/attempt:'||s.attempt||'/session:'||s.session||'/sub:'||s.name)
$$;
