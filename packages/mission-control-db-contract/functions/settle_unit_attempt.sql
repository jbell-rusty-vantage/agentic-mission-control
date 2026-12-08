-- 05-engine, section 8, Function `settle_unit_attempt(p_run_id uuid, p_address text, p_attempt integer,
-- p_settlement text, p_saved_result jsonb, p_result_hash text) -> boolean`: the attempt's settlement row,
-- written by the unit side after its unit's row is read FOR SHARE; records each output's use of its blob
-- through 07's use_blob. True when this call wrote the settlement.
CREATE FUNCTION mission_control.settle_unit_attempt(p_run_id uuid, p_address text, p_attempt integer,
                                                    p_settlement text, p_saved_result jsonb,
                                                    p_result_hash text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_status text;
  v_held boolean;
  v_current_attempt integer;
  v_a mission_control.unit_attempt%ROWTYPE;
  v_unit_settled boolean;
  v_output jsonb;
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('scopes:'||p_run_id,0));
  -- 1. The unit's row, read and locked before the attempt is written.
  SELECT status, held, attempt INTO v_status, v_held, v_current_attempt FROM mission_control.unit
   WHERE run_id = p_run_id AND address = p_address
   FOR SHARE;
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'MC506', MESSAGE = 'UNIT_UNKNOWN',
      DETAIL = json_build_object('run_id', p_run_id, 'address', p_address)::text;
  END IF;
  -- 2. Guard: the attempt row exists.
  SELECT * INTO v_a FROM mission_control.unit_attempt
   WHERE run_id = p_run_id AND address = p_address AND attempt = p_attempt
   FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'MC506', MESSAGE = 'UNIT_UNKNOWN',
      DETAIL = json_build_object('run_id', p_run_id, 'address', p_address, 'attempt', p_attempt)::text;
  END IF;
  -- The original reservation can outlive an invalidation, tick settlement or caller replacement.
  UPDATE mission_control.stage_call SET released_at=now()
    WHERE run_id=p_run_id AND address=p_address AND attempt=p_attempt AND released_at IS NULL
      AND EXISTS (SELECT 1 FROM mission_control.run r WHERE r.id=callee_run_id AND r.status='ended');
  -- 3. Settled by the tick: a repeat, whatever the arguments.
  IF v_a.settled_by = 'tick' THEN
    RETURN false;
  END IF;
  -- 4. Guard: the class, and a settlement the unit side wrote before.
  IF p_settlement IS NULL OR p_settlement NOT IN ('complete', 'incomplete', 'declined', 'cut_short', 'refused',
                                                  'uncertain', 'stopped', 'fault') THEN
    RAISE EXCEPTION USING ERRCODE = 'MC509', MESSAGE = 'SETTLEMENT_CONFLICT',
      DETAIL = json_build_object('run_id', p_run_id, 'address', p_address, 'attempt', p_attempt,
                                 'settlement', p_settlement)::text;
  END IF;
  IF v_a.settled_by = 'unit' THEN
    IF v_a.settlement = p_settlement AND v_a.result_hash IS NOT DISTINCT FROM p_result_hash THEN
      RETURN false;
    END IF;
    RAISE EXCEPTION USING ERRCODE = 'MC509', MESSAGE = 'SETTLEMENT_CONFLICT',
      DETAIL = json_build_object('run_id', p_run_id, 'address', p_address, 'attempt', p_attempt,
                                 'settlement', p_settlement, 'stored_settlement', v_a.settlement,
                                 'result_hash', p_result_hash, 'stored_hash', v_a.result_hash)::text;
  END IF;
  -- reading: a saved result that is not an object whose `outputs` is an array of objects (unit_attempt's CHECK),
  -- or a null saved result or result hash (all null or all set, 05 8 Table `unit_attempt`, with the settlement
  -- set here), or a result hash outside the column's form, is a defect: MC599 saved_result_invalid, raised before
  -- any write, so that no error outside the class MC rises from the columns (01 8; 05 8).
  IF p_saved_result IS NULL OR p_result_hash IS NULL
     OR jsonb_typeof(p_saved_result) <> 'object'
     OR jsonb_typeof(p_saved_result -> 'outputs') IS DISTINCT FROM 'array'
     OR jsonb_path_exists(p_saved_result, '$.outputs[*] ? (@.type() != "object")')
     OR p_result_hash !~ '^sha256:[0-9a-f]{64}$' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC599', MESSAGE = 'saved_result_invalid',
      DETAIL = json_build_object('run_id', p_run_id, 'address', p_address, 'attempt', p_attempt,
                                 'saved_result_type', jsonb_typeof(p_saved_result),
                                 'outputs_type', jsonb_typeof(p_saved_result -> 'outputs'),
                                 'result_hash', p_result_hash)::text;
  END IF;
  -- 5. The settlement; decided at once when the unit is already settled.
  v_unit_settled := v_current_attempt <> p_attempt
                    OR v_status IN ('accepted', 'skipped', 'cancelled', 'invalidated')
                    OR (v_status IN ('rejected', 'failed') AND NOT v_held);
  UPDATE mission_control.unit_attempt
     SET settlement = p_settlement, settled_by = 'unit', saved_result = p_saved_result,
         result_hash = p_result_hash, settled_at = now(),
         decided_at = CASE WHEN v_unit_settled THEN now() ELSE NULL END
   WHERE run_id = p_run_id AND address = p_address AND attempt = p_attempt;
  UPDATE mission_control.budget_waiter SET state=CASE WHEN expires_at<=statement_timestamp() THEN 'expired'
      WHEN p_settlement='stopped' THEN 'stopped' ELSE 'replaced' END
    WHERE run_id=p_run_id AND address=p_address AND attempt=p_attempt AND state IN ('parked','released');
  -- 6. Each output's use of its blob, through 07's use_blob.
  PERFORM mission_control.close_subagent_sessions(p_run_id,p_address,p_attempt);
  FOR v_output IN SELECT e FROM jsonb_array_elements(COALESCE(p_saved_result->'outputs', '[]'::jsonb)) AS e LOOP
    PERFORM mission_control.use_blob(mission_control.current_tenant(), v_output->>'hash', 'unit_attempt',
                                     p_run_id::text || '/' || p_address || '/' || p_attempt::text || '/'
                                     || (v_output->>'name'));
  END LOOP;
  RETURN true;
END
$$;
