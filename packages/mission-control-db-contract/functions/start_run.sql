-- 05-engine, section 8, Function `start_run(p_run_id uuid, p_decision_id uuid, p_operation text, p_audit_id uuid,
-- p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb, p_request_id text) -> jsonb`: starts a `pending`
-- run: 04's `decide_launch` first, then the run `active`, one unit for each stage of the root graph, the root
-- head, the start's decision row and `run.started`; the last statement numbers the transaction's journal rows.
-- reading: a missing `effective_run_configuration` row is a defect, MC599 `configuration_missing`.
CREATE FUNCTION mission_control.start_run(p_run_id uuid, p_decision_id uuid, p_operation text, p_audit_id uuid,
                                          p_subject_id uuid,
                                          p_actor_chain jsonb, p_authority jsonb, p_request_id text)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v record;
  v_run mission_control.run%ROWTYPE;
  v_graph jsonb;
  v_stage_configurations jsonb;
  v_address text;
  v_stage jsonb;
  v_created jsonb := '[]'::jsonb;
  v_body jsonb;
  v_ordinal integer;
  v_started_at timestamptz;
BEGIN
  -- 1. 04's part: every check and write of the Launch gate.
  SELECT d.repeated, d.decision_id, d.decision_kind, d.sponsor_id INTO v
    FROM mission_control.decide_launch(p_run_id, p_decision_id, p_operation, p_audit_id, p_subject_id, p_actor_chain,
                                       p_authority, p_request_id) AS d;
  -- 2. A repeat: write nothing, return the first result.
  IF v.repeated THEN
    SELECT * INTO v_run FROM mission_control.run WHERE id = p_run_id;
    RETURN jsonb_build_object('run_id', p_run_id, 'decision_id', v.decision_id, 'decision_kind', v.decision_kind,
                              'sponsor_id', v.sponsor_id, 'status', v_run.status, 'started_at', v_run.started_at,
                              'repeated', true);
  END IF;
  -- 3. Guard: the run is pending.
  SELECT * INTO v_run FROM mission_control.run WHERE id = p_run_id;
  IF NOT FOUND OR v_run.status <> 'pending' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC599', MESSAGE = 'run_not_pending',
      DETAIL = json_build_object('run_id', p_run_id, 'status', v_run.status)::text;
  END IF;
  -- 4. 04's sealed graph and stage configurations.
  SELECT c.graph::jsonb, c.stage_configurations INTO v_graph, v_stage_configurations
    FROM mission_control.effective_run_configuration c WHERE c.run_id = p_run_id;
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'MC599', MESSAGE = 'configuration_missing',
      DETAIL = json_build_object('run_id', p_run_id)::text;
  END IF;
  -- 5. The run active.
  v_started_at := now();
  UPDATE mission_control.run SET status = 'active', sponsor_id = v.sponsor_id, started_at = v_started_at
   WHERE id = p_run_id;
  PERFORM mission_control.open_run_money(p_run_id,v.sponsor_id,(v_graph->'ceilings'->>'run_usd_micros')::bigint);
  -- 6. One unit for each stage of the root graph, in the graph's order.
  FOR v_address IN SELECT a FROM jsonb_array_elements_text(v_graph->'order') WITH ORDINALITY AS t(a, n)
                    WHERE position('/' in a) = 0 ORDER BY n LOOP
    v_stage := v_graph->'stages'->v_address;
    INSERT INTO mission_control.unit (tenant_id, run_id, address, stage, kind, parent, scope, configuration_hash,
                                      status, held, attempt, wait_reason, updated_at, product_hash)
    VALUES (mission_control.current_tenant(), p_run_id, v_address, v_address, v_stage->>'kind', '', '',
            v_stage_configurations->>v_address, 'blocked', false, 0, 'upstream', now(),
            (SELECT graph_hash FROM mission_control.effective_run_configuration WHERE run_id=p_run_id));
    v_created := v_created || jsonb_build_array(jsonb_build_object('address', v_address, 'stage', v_address,
                                                                   'kind', v_stage->>'kind', 'parent', ''));
  END LOOP;
  -- 7. The root head, with its hint set so that the first tick runs at once.
  INSERT INTO mission_control.run_head (tenant_id, run_id, scope, position, hint, hint_set_at)
  VALUES (mission_control.current_tenant(), p_run_id, '', 0, true, now());
  -- 8. The start's decision row.
  v_body := jsonb_build_object('created', v_created, 'decisions', '[]'::jsonb, 'plans', '[]'::jsonb,
                               'next_wake', NULL, 'more', false);
  SELECT COALESCE(max(ordinal), 0) + 1 INTO v_ordinal FROM mission_control.run_journal
   WHERE run_id = p_run_id AND tx = txid_current();
  INSERT INTO mission_control.run_journal (tenant_id, run_id, tx, ordinal, position, kind, scope, source, body,
                                           body_hash, at)
  VALUES (mission_control.current_tenant(), p_run_id, txid_current(), v_ordinal, NULL, 'decision', '', 'start',
          v_body, 'sha256:' || encode(sha256(convert_to(v_body::text, 'UTF8')), 'hex'), now());
  -- 9. The event run.started, through 07's Event writer.
  PERFORM mission_control.append_event(p_run_id, '', 'run.started', '', 0,
                                       jsonb_build_object('launch_decision', v.decision_id));
  -- 10. The last statement: number the transaction's rows of the run, in ordinal order, and move the head.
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
                      WHERE numbered.kind = 'decision' AND numbered.scope = ''),
         ticked_at = now()
   WHERE h.run_id = p_run_id AND h.scope = '';
  RETURN jsonb_build_object('run_id', p_run_id, 'decision_id', v.decision_id, 'decision_kind', v.decision_kind,
                            'sponsor_id', v.sponsor_id, 'status', 'active', 'started_at', v_started_at,
                            'repeated', false);
END
$$;
