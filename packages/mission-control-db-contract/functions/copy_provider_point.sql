-- 15 §8. Native, same-unit provider restore. Cross-run starts need an authorized derived-run seed.
CREATE FUNCTION mission_control.copy_provider_point(
  p_run_id uuid, p_unit_address text, p_attempt integer, p_source_session integer,
  p_source_thread text, p_namespace text, p_checkpoint text,
  p_destination_session integer, p_destination_thread text) RETURNS jsonb
LANGUAGE sql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
 SELECT mission_control.restore_fork_point(p_run_id,p_unit_address,p_attempt,p_source_session,p_source_thread,
   p_namespace,p_checkpoint,p_destination_session,p_destination_thread,p_run_id,p_attempt)
$$;
