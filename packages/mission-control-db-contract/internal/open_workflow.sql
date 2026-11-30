-- 04-launch, section 8, Function `open_workflow(p_workflow_id uuid, p_owner uuid) -> uuid`: tenant-scoped,
-- internal until build step 7 (its one caller is seal_configuration); opens one workflow row, idempotent on
-- p_workflow_id, and refuses another owner.
CREATE FUNCTION mission_control.open_workflow(p_workflow_id uuid, p_owner uuid) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_owner uuid;
BEGIN
  -- Guard 1.
  IF p_workflow_id IS NULL OR p_owner IS NULL
     OR NOT EXISTS (SELECT 1 FROM mission_control.principal WHERE id = p_owner) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'workflow_invalid',
      DETAIL = json_build_object('workflow_id', p_workflow_id, 'owner', p_owner)::text;
  END IF;
  INSERT INTO mission_control.workflow (id, tenant_id, owner_id, opened_at)
  VALUES (p_workflow_id, mission_control.current_tenant(), p_owner, now())
  ON CONFLICT (id) DO NOTHING;
  -- Guard 2: after the insert, the row has another owner (or is not the tenant's).
  SELECT owner_id INTO v_owner FROM mission_control.workflow WHERE id = p_workflow_id;
  IF v_owner IS DISTINCT FROM p_owner THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'workflow_owner_differs',
      DETAIL = json_build_object('workflow_id', p_workflow_id, 'owner', p_owner)::text;
  END IF;
  RETURN p_workflow_id;
END
$$;
