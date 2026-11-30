-- 04-launch, section 8, Function `write_audit_row(p_id uuid, p_operation text, p_request_id text,
-- p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb, p_decision_id uuid, p_rule_id text,
-- p_policy_version integer, p_outcome text, p_inputs jsonb, p_on_behalf_of jsonb) -> uuid`: internal; writes
-- the one audit row of an act, in the act's transaction. Idempotent on (tenant_id, operation, request_id).
CREATE FUNCTION mission_control.write_audit_row(p_id uuid, p_operation text, p_request_id text, p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb, p_decision_id uuid, p_rule_id text, p_policy_version integer, p_outcome text, p_inputs jsonb, p_on_behalf_of jsonb) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_actor jsonb;
  v_id uuid;
BEGIN
  -- Guard 1.
  IF p_id IS NULL
     OR p_operation IS NULL OR p_operation !~ '^[a-z][a-z0-9_]{0,39}$'
     OR p_request_id IS NULL OR p_request_id !~ '^[A-Za-z0-9._:-]{1,128}$'
     OR p_outcome IS NULL OR p_outcome = ''
     OR jsonb_typeof(p_inputs) IS DISTINCT FROM 'object'
     OR jsonb_typeof(p_authority) IS DISTINCT FROM 'object' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'audit_invalid',
      DETAIL = json_build_object('id', p_id, 'operation', p_operation, 'request_id', p_request_id)::text;
  END IF;
  -- Guard 2: every actor names a principal row of the tenant of the kind given; the subject names a row.
  IF jsonb_typeof(p_actor_chain) IS DISTINCT FROM 'array' OR jsonb_array_length(p_actor_chain) < 1 THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'actor_unknown',
      DETAIL = json_build_object('actor_chain', p_actor_chain)::text;
  END IF;
  FOR v_actor IN SELECT value FROM jsonb_array_elements(p_actor_chain) LOOP
    IF jsonb_typeof(v_actor) IS DISTINCT FROM 'object'
       OR coalesce(v_actor ->> 'principal', '') !~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'
       OR NOT EXISTS (
         SELECT 1 FROM mission_control.principal
         WHERE id = (v_actor ->> 'principal')::uuid AND kind = v_actor ->> 'kind') THEN
      RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'actor_unknown',
        DETAIL = json_build_object('actor', v_actor)::text;
    END IF;
  END LOOP;
  IF p_subject_id IS NULL OR NOT EXISTS (SELECT 1 FROM mission_control.principal WHERE id = p_subject_id) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'actor_unknown',
      DETAIL = json_build_object('subject_id', p_subject_id)::text;
  END IF;
  -- Guard 3.
  IF (p_rule_id IS NULL) <> (p_policy_version IS NULL) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'audit_invalid',
      DETAIL = json_build_object('rule_id', p_rule_id, 'policy_version', p_policy_version)::text;
  END IF;
  INSERT INTO mission_control.audit_row (id, tenant_id, operation, request_id, subject_id, actor_chain, authority,
    rule_id, policy_version, decision_id, outcome, inputs, on_behalf_of, at)
  VALUES (p_id, mission_control.current_tenant(), p_operation, p_request_id, p_subject_id, p_actor_chain,
    p_authority, p_rule_id, p_policy_version, p_decision_id, p_outcome, p_inputs, p_on_behalf_of, now())
  ON CONFLICT (tenant_id, operation, request_id) DO NOTHING
  RETURNING id INTO v_id;
  -- reading: "Returns: the row's id": on a conflict, the id of the row that stands
  IF v_id IS NULL THEN
    SELECT id INTO v_id FROM mission_control.audit_row
    WHERE tenant_id = mission_control.current_tenant() AND operation = p_operation AND request_id = p_request_id;
  END IF;
  RETURN v_id;
END
$$;
