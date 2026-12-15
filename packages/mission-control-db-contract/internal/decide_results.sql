-- 05-engine, section 8, Function `decide_results(p_run_id uuid, p_scope text, p_decisions jsonb) -> integer`:
-- applies the decisions of kinds `decide`, `skip` and `route`, in order, and returns how many it applied.
-- Called by `apply_decisions` only. Locks each unit's row before its attempt's (the order of rows).
-- reading: a decision whose attempt row is missing (cause settlement or condition) raises UNIT_UNKNOWN, which
-- names "a unit or an attempt the run does not hold".
-- reading: a `skip` checks that its unit exists in the scope (UNIT_UNKNOWN), as a `decide` does.
-- A condition returning an existing attempt to running is a resume. Initial admission
-- and skipping have separate writers. A repeated observation is not a transition.
CREATE FUNCTION mission_control.decide_results(p_run_id uuid, p_scope text, p_decisions jsonb) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_d jsonb;
  v_o jsonb;
  v_count integer := 0;
  v_address text;
  v_attempt integer;
  v_old_status text;
  v_new_status text;
  v_a mission_control.unit_attempt%ROWTYPE;
  v_ids jsonb;
  v_fact record;
  v_stored text;
  v_request uuid;
BEGIN
  FOR v_d IN SELECT e FROM jsonb_array_elements(COALESCE(p_decisions, '[]'::jsonb)) WITH ORDINALITY AS t(e, n)
             ORDER BY n LOOP
    v_address := v_d->>'address';
    IF v_d->>'kind' = 'decide' THEN
      v_attempt := COALESCE((v_d->>'attempt')::integer, 0);
      v_new_status := v_d->>'status';
      SELECT status INTO v_old_status FROM mission_control.unit
       WHERE run_id = p_run_id AND address = v_address AND scope = p_scope
       FOR UPDATE;
      IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'MC506', MESSAGE = 'UNIT_UNKNOWN',
          DETAIL = json_build_object('run_id', p_run_id, 'scope', p_scope, 'address', v_address)::text;
      END IF;
      UPDATE mission_control.unit
         SET status = v_new_status,
             held = COALESCE((v_d->>'held')::boolean, false),
             wait_reason = v_d->>'wait_reason',
             wait_detail = v_d->>'wait_detail',
             reason = v_d->>'reason',
             reason_detail = v_d->>'reason_detail',
             release_result = COALESCE(v_d->>'release_result', release_result),
             ready_at = CASE WHEN ready_at IS NULL AND v_d->>'cause' = 'release' THEN now() ELSE ready_at END,
             updated_at = now()
       WHERE run_id = p_run_id AND address = v_address;

      IF v_d->>'cause' = 'settlement' THEN
        SELECT * INTO v_a FROM mission_control.unit_attempt
         WHERE run_id = p_run_id AND address = v_address AND attempt = v_attempt
         FOR UPDATE;
        IF NOT FOUND THEN
          RAISE EXCEPTION USING ERRCODE = 'MC506', MESSAGE = 'UNIT_UNKNOWN',
            DETAIL = json_build_object('run_id', p_run_id, 'address', v_address, 'attempt', v_attempt)::text;
        END IF;
        IF v_a.settled_at IS NULL OR v_a.decided_at IS NOT NULL
           OR v_a.result_hash IS DISTINCT FROM v_d->>'settlement_hash' THEN
          RAISE EXCEPTION USING ERRCODE = 'MC511', MESSAGE = 'DECISION_CONFLICT',
            DETAIL = json_build_object('run_id', p_run_id, 'address', v_address, 'attempt', v_attempt,
                                       'settlement_hash', v_d->>'settlement_hash',
                                       'stored_hash', v_a.result_hash)::text;
        END IF;
        UPDATE mission_control.unit_attempt SET decided_at = now()
         WHERE run_id = p_run_id AND address = v_address AND attempt = v_attempt;
        IF v_new_status = 'accepted' THEN
          PERFORM mission_control.accept_outputs(p_run_id, v_address, v_attempt, v_d->'accepted');
          FOR v_fact IN SELECT key, value FROM jsonb_each(COALESCE(v_d->'facts', '{}'::jsonb)) LOOP
            INSERT INTO mission_control.fact (tenant_id, run_id, address, name, value, attempt, decided_at)
            VALUES (mission_control.current_tenant(), p_run_id, v_address,
                    substr(v_fact.key, position('.' in v_fact.key) + 1), v_fact.value, v_attempt, now());
          END LOOP;
        END IF;
      ELSIF v_d->>'cause' = 'condition' THEN
        UPDATE mission_control.unit_attempt
           SET conditions_decided = (v_d->>'condition_index')::integer + 1
         WHERE run_id = p_run_id AND address = v_address AND attempt = v_attempt;
        IF NOT FOUND THEN
          RAISE EXCEPTION USING ERRCODE = 'MC506', MESSAGE = 'UNIT_UNKNOWN',
            DETAIL = json_build_object('run_id', p_run_id, 'address', v_address, 'attempt', v_attempt)::text;
        END IF;
      END IF;

      IF COALESCE((v_d->>'settles')::boolean, false) THEN
        UPDATE mission_control.unit_attempt
           SET settlement = 'stopped', settled_by = 'tick', saved_result = '{"outputs": []}'::jsonb,
               result_hash = 'sha256:b08492e54429a493c95c96d3ac1f259e3d81e51724193cb998c89a607b3f61ac',
               settled_at = now(), decided_at = now()
         WHERE run_id = p_run_id AND address = v_address AND attempt = v_attempt AND settled_at IS NULL;
      END IF;
      IF v_d->>'cause' = 'cancel' THEN
        UPDATE mission_control.unit_attempt SET decided_at = now()
         WHERE run_id = p_run_id AND address = v_address AND attempt = v_attempt
           AND settled_at IS NOT NULL AND decided_at IS NULL;
      END IF;

      IF v_new_status = 'running' AND v_old_status IN ('paused', 'waiting')
         AND v_d->>'cause' = 'condition' THEN
        PERFORM mission_control.append_event(p_run_id, p_scope, 'stage.resumed', v_address, v_attempt,
                                             '{}'::jsonb);
      ELSIF v_new_status IS DISTINCT FROM v_old_status
         AND v_new_status IN ('ready', 'accepted', 'rejected', 'failed', 'waiting', 'paused', 'cancelled') THEN
        v_ids := '{}'::jsonb;
        IF v_d->'witness' IS NOT NULL AND v_d->'witness' <> 'null'::jsonb THEN
          v_ids := v_ids || jsonb_build_object('activation', v_d->'witness');
        END IF;
        IF v_new_status = 'cancelled' AND v_d->>'reason' IS NOT NULL THEN
          v_ids := v_ids || jsonb_build_object('reason', v_d->>'reason');
        END IF;
        IF v_d->>'cause' = 'settlement' THEN
          v_ids := v_ids || jsonb_build_object('result_hash', v_d->>'settlement_hash');
          IF v_d->>'wait_reason' = 'person' AND v_d->>'wait_detail' IN ('fault','rejected') THEN
            INSERT INTO mission_control.stage_request
              (tenant_id,request_ref,run_id,address,attempt,reviewer,version,request_kind,question,choices)
            SELECT r.tenant_id,gen_random_uuid(),r.id,v_address,v_attempt,r.sponsor_id,1,'terminal_hold',
                   'Record a final failure for this held attempt?', '["final_fail"]'::jsonb
              FROM mission_control.run r JOIN mission_control.principal p ON p.id=r.sponsor_id AND p.tenant_id=r.tenant_id AND p.kind='person'
             WHERE r.id=p_run_id
            RETURNING request_ref INTO v_request;
            IF v_request IS NOT NULL THEN
              v_ids := v_ids || jsonb_build_object('request_ref',v_request);
              PERFORM mission_control.append_event(p_run_id,p_scope,'request.opened',v_address,v_attempt,
                jsonb_build_object('request_ref',v_request,'version',1,'kind','terminal_hold'));
            END IF;
          END IF;
        END IF;
        PERFORM mission_control.append_event(p_run_id, p_scope, 'stage.' || v_new_status, v_address, v_attempt,
                                             v_ids);
      END IF;
      v_count := v_count + 1;

    ELSIF v_d->>'kind' = 'skip' THEN
      UPDATE mission_control.unit
         SET status = 'skipped', release_result = 'skip', reason = v_d->>'reason',
             wait_reason = NULL, wait_detail = NULL, updated_at = now()
       WHERE run_id = p_run_id AND address = v_address AND scope = p_scope;
      IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'MC506', MESSAGE = 'UNIT_UNKNOWN',
          DETAIL = json_build_object('run_id', p_run_id, 'scope', p_scope, 'address', v_address)::text;
      END IF;
      PERFORM mission_control.append_event(p_run_id, p_scope, 'stage.skipped', v_address, 0,
                                           jsonb_build_object('reason', v_d->>'reason'));
      v_count := v_count + 1;

    ELSIF v_d->>'kind' = 'route' THEN
      v_address := v_d->>'upstream';
      FOR v_o IN SELECT e FROM jsonb_array_elements(COALESCE(v_d->'outcomes', '[]'::jsonb)) AS e LOOP
        INSERT INTO mission_control.edge_outcome (tenant_id, run_id, upstream, consumer, form, outcome, decided_at)
        VALUES (mission_control.current_tenant(), p_run_id, v_address, v_o->>'consumer', v_o->>'form',
                v_o->>'outcome', now())
        ON CONFLICT (run_id, upstream, consumer, form) DO NOTHING;
        IF NOT FOUND THEN
          SELECT outcome INTO v_stored FROM mission_control.edge_outcome
           WHERE run_id = p_run_id AND upstream = v_address AND consumer = v_o->>'consumer'
             AND form = v_o->>'form';
          IF v_stored IS DISTINCT FROM v_o->>'outcome' THEN
            RAISE EXCEPTION USING ERRCODE = 'MC511', MESSAGE = 'DECISION_CONFLICT',
              DETAIL = json_build_object('run_id', p_run_id, 'upstream', v_address,
                                         'consumer', v_o->>'consumer', 'form', v_o->>'form',
                                         'stored_outcome', v_stored, 'outcome', v_o->>'outcome')::text;
          END IF;
        END IF;
      END LOOP;
      v_count := v_count + 1;
    END IF;
  END LOOP;
  RETURN v_count;
END
$$;
