-- 05-engine, section 8, Function `admit_units(p_run_id uuid, p_scope text, p_admits jsonb, p_plans jsonb)
-- -> integer`: for each `Admit`, in order, moves a `ready` unit to `running`, inserts its attempt's row with
-- the sealed plan and writes `stage.admitted`. Returns the number admitted. Called by `apply_decisions` only.
CREATE FUNCTION mission_control.admit_units(p_run_id uuid, p_scope text, p_admits jsonb, p_plans jsonb)
RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_d jsonb;
  v_plan jsonb;
  v_address text;
  v_attempt integer;
  v_unit mission_control.unit%ROWTYPE;
  v_count integer := 0;
BEGIN
  FOR v_d IN SELECT e FROM jsonb_array_elements(COALESCE(p_admits, '[]'::jsonb)) WITH ORDINALITY AS t(e, n)
             ORDER BY n LOOP
    v_address := v_d->>'address';
    v_attempt := (v_d->>'attempt')::integer;
    SELECT * INTO v_unit FROM mission_control.unit
     WHERE run_id = p_run_id AND address = v_address AND scope = p_scope
     FOR UPDATE;
    IF NOT FOUND THEN
      RAISE EXCEPTION USING ERRCODE = 'MC506', MESSAGE = 'UNIT_UNKNOWN',
        DETAIL = json_build_object('run_id', p_run_id, 'scope', p_scope, 'address', v_address)::text;
    END IF;
    SELECT p INTO v_plan FROM jsonb_array_elements(COALESCE(p_plans, '[]'::jsonb)) AS p
     WHERE p->>'address' = v_address AND (p->>'attempt')::integer = v_attempt
     LIMIT 1;
    IF v_unit.status <> 'ready' OR v_attempt IS DISTINCT FROM v_unit.attempt + 1 OR v_plan IS NULL
       OR EXISTS (SELECT 1 FROM mission_control.unit_attempt
                   WHERE run_id = p_run_id AND address = v_address AND attempt = v_attempt) THEN
      RAISE EXCEPTION USING ERRCODE = 'MC511', MESSAGE = 'DECISION_CONFLICT',
        DETAIL = json_build_object('run_id', p_run_id, 'address', v_address, 'attempt', v_attempt,
                                   'status', v_unit.status, 'unit_attempt', v_unit.attempt,
                                   'plan_given', v_plan IS NOT NULL)::text;
    END IF;
    UPDATE mission_control.unit
       SET status = 'running', attempt = v_attempt, wait_reason = NULL, wait_detail = NULL, updated_at = now()
     WHERE run_id = p_run_id AND address = v_address;
    INSERT INTO mission_control.unit_attempt (tenant_id, run_id, address, attempt, plan, plan_hash,
                                              configuration_hash, repair_turns, queue_class, admitted_at)
    VALUES (mission_control.current_tenant(), p_run_id, v_address, v_attempt, v_plan->'plan',
            v_plan->>'plan_hash', v_unit.configuration_hash, (v_d->>'repair_turns')::integer,
            v_d->>'queue_class', now());
    PERFORM mission_control.append_event(p_run_id, p_scope, 'stage.admitted', v_address, v_attempt,
                                         jsonb_build_object('plan_hash', v_plan->>'plan_hash'));
    v_count := v_count + 1;
  END LOOP;
  RETURN v_count;
END
$$;
