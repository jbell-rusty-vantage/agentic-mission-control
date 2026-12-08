CREATE FUNCTION mission_control.compare_fork_lines(p_left uuid,p_right uuid,p_snapshot uuid,p_actor uuid) RETURNS jsonb
LANGUAGE sql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
 SELECT mission_control.compare_fork_judge(p_left,p_right,p_snapshot,p_actor,NULL,NULL,NULL);
$$;
