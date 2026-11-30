-- 05-engine, section 8, Function `create_pending_run(p_run_id uuid, p_workflow_id uuid, p_configuration_hash text,
-- p_parent_run_id uuid, p_root_run_id uuid) -> void`: writes the run's row as `pending`, inside 04's
-- `seal_configuration`. Idempotent on the run's id; other values for a taken id raise RUN_ID_TAKEN.
-- reading: the null guard names no code of 05's table (MC501 to MC511), so it is a defect: MC599 with the
-- message run_invalid (05 8, "a defect raises MC599 with a message in snake_case").
CREATE FUNCTION mission_control.create_pending_run(p_run_id uuid, p_workflow_id uuid, p_configuration_hash text,
                                                   p_parent_run_id uuid, p_root_run_id uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_row mission_control.run%ROWTYPE;
BEGIN
  IF p_run_id IS NULL OR p_workflow_id IS NULL OR p_configuration_hash IS NULL OR p_root_run_id IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC599', MESSAGE = 'run_invalid',
      DETAIL = json_build_object('run_id', p_run_id, 'workflow_id', p_workflow_id,
        'configuration_hash', p_configuration_hash, 'root_run_id', p_root_run_id)::text;
  END IF;
  INSERT INTO mission_control.run (tenant_id, id, workflow_id, configuration_hash, parent_run_id, root_run_id,
                                   status, position, created_at)
  VALUES (mission_control.current_tenant(), p_run_id, p_workflow_id, p_configuration_hash, p_parent_run_id,
          p_root_run_id, 'pending', 0, now())
  ON CONFLICT (id) DO NOTHING;
  IF FOUND THEN
    RETURN;
  END IF;
  SELECT * INTO v_row FROM mission_control.run WHERE id = p_run_id;
  IF NOT FOUND
     OR v_row.workflow_id IS DISTINCT FROM p_workflow_id
     OR v_row.configuration_hash IS DISTINCT FROM p_configuration_hash
     OR v_row.parent_run_id IS DISTINCT FROM p_parent_run_id
     OR v_row.root_run_id IS DISTINCT FROM p_root_run_id THEN
    RAISE EXCEPTION USING ERRCODE = 'MC504', MESSAGE = 'RUN_ID_TAKEN',
      DETAIL = json_build_object('run_id', p_run_id)::text;
  END IF;
END
$$;
