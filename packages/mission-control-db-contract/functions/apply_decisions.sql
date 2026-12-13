-- 05-engine, section 8, Function `apply_decisions(p_run_id uuid, p_scope text, p_tick_id uuid,
-- p_loaded_position bigint, p_decisions jsonb, p_plans jsonb, p_record jsonb) -> jsonb`: the tick's decision
-- transaction: the tick lock, the stored reply of a repeat, the head's compare-and-set, the decisions'
-- writes, the decision row, the work list and the tick record, the run's end, then the numbering of the
-- positions with the head's move. Returns {start, cancel, ended, next_wake, more, repeated}.
-- reading: a missing head row raises HEAD_MOVED; a missing run raises RUN_NOT_ACTIVE.
-- reading: the decision row's "plans" are objects {address, attempt, plan_hash}, as the table's body names them.
CREATE FUNCTION mission_control.apply_decisions(p_run_id uuid, p_scope text, p_tick_id uuid,
                                                p_loaded_position bigint, p_decisions jsonb, p_plans jsonb,
                                                p_record jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_t0 timestamptz;
  v_granted timestamptz;
  v_lock_wait_ms integer;
  v_work jsonb;
  v_head bigint;
  v_status text;
  v_result text;
  v_decisions jsonb := COALESCE(p_decisions->'decisions', '[]'::jsonb);
  v_results jsonb;
  v_admits jsonb;
  v_complete jsonb;
  v_body jsonb;
  v_ordinal integer;
  v_inserted boolean := false;
  v_listed jsonb;
  v_ended text;
  v_container jsonb;
  v_created jsonb := '[]'::jsonb;
BEGIN
  -- 1. The tick lock.
  v_t0 := clock_timestamp();
  IF p_decisions->>'scheduler' IN ('scheduler@3','scheduler@4') THEN
    PERFORM pg_advisory_xact_lock(hashtextextended('scopes:' || p_run_id, 0));
  END IF;
  PERFORM pg_advisory_xact_lock(hashtextextended('tick:' || p_run_id || ':' || p_scope, 0));
  v_granted := clock_timestamp();
  v_lock_wait_ms := (extract(epoch FROM v_granted - v_t0) * 1000)::integer;
  -- 2. Idempotency: the stored reply.
  SELECT work INTO v_work FROM mission_control.tick_record WHERE tick_id = p_tick_id;
  IF FOUND THEN
    RETURN jsonb_set(v_work, '{repeated}', 'true'::jsonb);
  END IF;
  -- 3. Guard: the head, locked first.
  SELECT position INTO v_head FROM mission_control.run_head
   WHERE run_id = p_run_id AND scope = p_scope
   FOR UPDATE;
  IF FOUND AND p_decisions->>'scheduler' IN ('scheduler@3','scheduler@4') THEN
    SELECT max(position) INTO v_head FROM mission_control.run_head WHERE run_id=p_run_id;
  END IF;
  IF v_head IS NULL OR v_head IS DISTINCT FROM p_loaded_position THEN
    RAISE EXCEPTION USING ERRCODE = 'MC501', MESSAGE = 'HEAD_MOVED',
      DETAIL = json_build_object('run_id', p_run_id, 'scope', p_scope, 'loaded_position', p_loaded_position,
                                 'head', v_head)::text;
  END IF;
  -- 4. Guard: the run is active, or ended with no decision.
  SELECT status, result INTO v_status, v_result FROM mission_control.run WHERE id = p_run_id;
  IF NOT (v_status IS NOT DISTINCT FROM 'active' OR (v_status='paused' AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements(v_decisions) d WHERE d->>'kind'='admit'))
          OR (v_status IS NOT DISTINCT FROM 'ended' AND jsonb_array_length(v_decisions) = 0)) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC502', MESSAGE = 'RUN_NOT_ACTIVE',
      DETAIL = json_build_object('run_id', p_run_id, 'status', v_status,
                                 'decisions', jsonb_array_length(v_decisions))::text;
  END IF;
  -- 5. Guard: the kinds built at step 2, and the argument's size.
  IF EXISTS (SELECT 1 FROM jsonb_array_elements(v_decisions) AS e
              WHERE (e->>'kind') IS NULL OR e->>'kind' NOT IN ('decide', 'skip', 'route', 'admit', 'complete')
                    AND NOT (p_decisions->>'scheduler' IN ('scheduler@3','scheduler@4') AND e->>'kind' IN ('expand','iterate'))) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC505', MESSAGE = 'DECISION_NOT_BUILT',
      DETAIL = json_build_object('run_id', p_run_id, 'kinds',
        (SELECT jsonb_agg(DISTINCT e->>'kind') FROM jsonb_array_elements(v_decisions) AS e))::text;
  END IF;
  IF octet_length(p_decisions::text) > 4194304 THEN
    RAISE EXCEPTION USING ERRCODE = 'MC510', MESSAGE = 'JOURNAL_ROW_TOO_LARGE',
      DETAIL = json_build_object('run_id', p_run_id, 'bytes', octet_length(p_decisions::text))::text;
  END IF;
  -- 6. The writes of the decisions.
  SELECT COALESCE(jsonb_agg(e ORDER BY n), '[]'::jsonb) INTO v_results
    FROM jsonb_array_elements(v_decisions) WITH ORDINALITY AS t(e, n)
   WHERE e->>'kind' IN ('decide', 'skip', 'route');
  SELECT COALESCE(jsonb_agg(e ORDER BY n), '[]'::jsonb) INTO v_admits
    FROM jsonb_array_elements(v_decisions) WITH ORDINALITY AS t(e, n)
   WHERE e->>'kind' = 'admit';
  SELECT e INTO v_complete FROM jsonb_array_elements(v_decisions) WITH ORDINALITY AS t(e, n)
   WHERE e->>'kind' = 'complete' ORDER BY n LIMIT 1;
  IF p_decisions->>'scheduler' IN ('scheduler@3','scheduler@4') THEN
    FOR v_body IN SELECT jsonb_build_object('scope',u.scope,'rows',jsonb_agg(e ORDER BY n))
      FROM jsonb_array_elements(v_results) WITH ORDINALITY AS d(e,n) JOIN mission_control.unit u
      ON u.run_id=p_run_id AND u.address=coalesce(e->>'address', e->>'upstream') GROUP BY u.scope LOOP
      PERFORM mission_control.decide_results(p_run_id,v_body->>'scope',v_body->'rows');
    END LOOP;
  ELSE
    PERFORM mission_control.decide_results(p_run_id, p_scope, v_results);
  END IF;
  FOR v_container IN SELECT e FROM jsonb_array_elements(v_decisions) AS e
      WHERE e->>'kind' IN ('expand','iterate') LOOP
    UPDATE mission_control.unit SET expansion=v_container->'expansion', updated_at=now()
      WHERE run_id=p_run_id AND scope=p_scope AND address=v_container->>'container' AND status='ready'
        AND (v_container->>'kind'='iterate' OR expansion IS NULL);
    IF NOT FOUND THEN
      RAISE EXCEPTION USING ERRCODE='MC511', MESSAGE='DECISION_CONFLICT';
    END IF;
    INSERT INTO mission_control.unit
      (tenant_id,run_id,address,stage,kind,parent,scope,product_hash,configuration_hash,item,
       status,held,attempt,wait_reason,updated_at)
      SELECT mission_control.current_tenant(),p_run_id,u->>'address',u->>'stage',u->>'kind',
        u->>'parent',coalesce(u->>'scope',p_scope),coalesce(u->>'product_hash',c.graph_hash),
        coalesce(u->>'configuration_hash',c.stage_configurations->>(u->>'stage')),u->'item',
        'blocked',false,0,'upstream',now()
      FROM jsonb_array_elements(v_container->'units') u CROSS JOIN mission_control.effective_run_configuration c
      WHERE c.run_id=p_run_id;
    v_created := v_created || (v_container->'units');
    INSERT INTO mission_control.run_head(tenant_id,run_id,scope,position,hint,hint_set_at)
      SELECT mission_control.current_tenant(),p_run_id,s,0,true,now()
      FROM jsonb_array_elements_text(coalesce(v_container->'scopes','[]'::jsonb)) s;
  END LOOP;
  IF jsonb_array_length(v_created)>0 THEN PERFORM mission_control.link_fork_heads(p_run_id); END IF;
  PERFORM mission_control.admit_units(p_run_id, p_scope, v_admits, p_plans);
  -- 7. The tick's decision row, when the decision set is not empty.
  IF jsonb_array_length(v_decisions) > 0 THEN
    v_body := jsonb_build_object(
      'created', v_created,
      'decisions', v_decisions,
      'plans', (SELECT COALESCE(jsonb_agg(jsonb_build_object('address', p->'address', 'attempt', p->'attempt',
                                                             'plan_hash', p->'plan_hash') ORDER BY n), '[]'::jsonb)
                  FROM jsonb_array_elements(COALESCE(p_plans, '[]'::jsonb)) WITH ORDINALITY AS t(p, n)),
      'next_wake', p_decisions->'next_wake',
      'more', p_decisions->'more');
    SELECT COALESCE(max(ordinal), 0) + 1 INTO v_ordinal FROM mission_control.run_journal
     WHERE run_id = p_run_id AND tx = txid_current();
    INSERT INTO mission_control.run_journal (tenant_id, run_id, tx, ordinal, position, kind, scope, source,
                                             tick_id, loaded_position, scheduler, body, body_hash, at)
    VALUES (mission_control.current_tenant(), p_run_id, txid_current(), v_ordinal, NULL, 'decision', p_scope,
            'tick', p_tick_id, p_loaded_position, p_decisions->>'scheduler', v_body,
            'sha256:' || encode(sha256(convert_to(v_body::text, 'UTF8')), 'hex'), now());
    v_inserted := true;
  END IF;
  -- 8. The work list, and the tick record.
  v_listed := mission_control.outstanding_work(p_run_id, p_scope, (p_decisions->>'silence_bound_s')::integer,
                                               v_complete IS NOT NULL);
  v_ended := CASE WHEN v_complete IS NOT NULL THEN v_complete->>'result'
                  WHEN v_status = 'ended' THEN v_result
                  ELSE NULL END;
  v_work := jsonb_build_object('start', v_listed->'start', 'cancel', v_listed->'cancel', 'ended', v_ended,
                               'next_wake', p_record->'next_wake', 'more', COALESCE(p_decisions->'more', 'false'),
                               'repeated', false);
  IF p_decisions->>'scheduler' IN ('scheduler@3','scheduler@4') THEN
    v_work := v_work || jsonb_build_object('scopes',(
      SELECT coalesce(jsonb_agg(h.scope ORDER BY h.scope),'[]'::jsonb)
      FROM mission_control.run_head h JOIN mission_control.unit u ON u.run_id=h.run_id
        AND u.address=regexp_replace(h.scope,'/scope:[0-9]+$','')
      WHERE h.run_id=p_run_id AND u.scope=p_scope AND h.ticked_at IS NULL
    ));
    IF p_scope<>'' AND NOT EXISTS (SELECT 1 FROM mission_control.unit u
      WHERE u.run_id=p_run_id AND u.scope=p_scope AND (u.held OR u.status NOT IN
      ('accepted','failed','rejected','cancelled','skipped','invalidated'))) THEN
      v_work := v_work || jsonb_build_object('ended','completed');
    END IF;
  END IF;
  INSERT INTO mission_control.tick_record (tenant_id, tick_id, run_id, scope, loaded_position, woke, started_at,
                                           lock_wait_ms, load_ms, step_ms, apply_ms, units_loaded, decided,
                                           admitted, starts_listed, cancels_listed, head_moved, work)
  VALUES (mission_control.current_tenant(), p_tick_id, p_run_id, p_scope, p_loaded_position,
          ARRAY(SELECT jsonb_array_elements_text(COALESCE(p_record->'woke', '[]'::jsonb))),
          (p_record->>'started_at')::timestamptz, v_lock_wait_ms,
          (p_record->>'load_ms')::integer, (p_record->>'step_ms')::integer,
          (extract(epoch FROM clock_timestamp() - v_granted) * 1000)::integer,
          (p_record->>'units_loaded')::integer, jsonb_array_length(v_decisions), jsonb_array_length(v_admits),
          jsonb_array_length(v_listed->'start'), jsonb_array_length(v_listed->'cancel'),
          (p_record->>'head_moved')::integer, v_work);
  -- 9. The run's end, after the unit_attempt rows, immediately before the last statement.
  IF v_complete IS NOT NULL THEN
    PERFORM mission_control.complete_run(p_run_id, v_complete->>'result', (v_complete->>'accepted')::boolean);
  END IF;
  -- 10. The last statement: number the transaction's rows of the run and move the head.
  IF v_inserted THEN
    WITH pending AS (
      SELECT j.tx, j.ordinal, row_number() OVER (ORDER BY j.ordinal) AS n
        FROM mission_control.run_journal j
       WHERE j.run_id = p_run_id AND j.tx = txid_current() AND j.position IS NULL
    ), taken AS (
      SELECT mission_control.take_positions(p_run_id, (SELECT count(*)::integer FROM pending)) AS first
    ), numbered AS (
      UPDATE mission_control.run_journal j
         SET position = taken.first + pending.n - 1
        FROM pending, taken
       WHERE j.run_id = p_run_id AND j.tx = pending.tx AND j.ordinal = pending.ordinal
      RETURNING j.position, j.kind, j.scope
    )
    UPDATE mission_control.run_head h
       SET position = (SELECT max(numbered.position) FROM numbered
                        WHERE numbered.kind = 'decision' AND numbered.scope = p_scope),
           ticked_at = now()
     WHERE h.run_id = p_run_id AND h.scope = p_scope;
  END IF;
  IF v_complete IS NOT NULL AND v_complete ? 'reviewed_exports' THEN
    PERFORM mission_control.freeze_export_selections(p_run_id, v_complete);
  END IF;
  RETURN v_work;
END
$$;
