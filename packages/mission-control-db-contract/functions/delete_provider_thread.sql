-- 06-provider-port-and-deep-agents-adapter, section 8, Function `delete_provider_thread(p_thread_id text) -> integer`:
-- removes every row of a session, in the three tables and in every namespace, for retention only, and returns the
-- number of checkpoints removed. Login: mc_dispatcher.
CREATE FUNCTION mission_control.delete_provider_thread(p_thread_id text) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_tenant uuid := mission_control.current_tenant();
  v_count integer;
BEGIN
  DELETE FROM mission_control.provider_checkpoint_write WHERE tenant_id = v_tenant AND thread_id = p_thread_id;
  DELETE FROM mission_control.provider_checkpoint WHERE tenant_id = v_tenant AND thread_id = p_thread_id;
  GET DIAGNOSTICS v_count = ROW_COUNT;
  DELETE FROM mission_control.provider_session WHERE tenant_id = v_tenant AND thread_id = p_thread_id;
  RETURN v_count;
END
$$;
