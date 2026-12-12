-- 04-launch, section 8, Function `seal_configuration(p_run_id uuid, p_approval_id uuid, ..., p_audit_inputs jsonb)
-- -> jsonb`: tenant-scoped; the seal of `submit`, in one transaction: the workflow, the effective run
-- configuration, 05's pending run, the one-start approval, the blob uses, the audit row and the event
-- `launch.waiting` with its one position. Idempotent on p_run_id: a repeat returns the first seal.
CREATE FUNCTION mission_control.seal_configuration(p_run_id uuid, p_approval_id uuid, p_short_code text, p_workflow_id uuid, p_owner uuid, p_version text, p_hash text, p_stable_hash text, p_per_run_hash text, p_document_hash text, p_plan_hash text, p_renderer_version integer, p_manifest_hash text, p_lock_hash text, p_check_result_id uuid, p_graph_hash text, p_compile_product_hash text, p_forecast_hash text, p_scheduler text, p_scope_width integer, p_silence_bound_s integer, p_reconcile_interval_s integer, p_admission_batch integer, p_fairness text, p_blobs text[], p_parent_run_id uuid, p_root_run_id uuid, p_graph text, p_stage_configurations jsonb, p_inputs jsonb, p_lapses_at timestamptz, p_operation text, p_audit_id uuid, p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb, p_request_id text, p_audit_inputs jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  c_hash constant text := '^sha256:[0-9a-f]{64}$';
  v_blob text;
  v_result jsonb;
  v_constraint text;
  v_moved jsonb;
BEGIN
  -- Guard 1.
  IF coalesce(p_hash, '') !~ c_hash OR coalesce(p_stable_hash, '') !~ c_hash
     OR coalesce(p_per_run_hash, '') !~ c_hash OR coalesce(p_document_hash, '') !~ c_hash
     OR coalesce(p_plan_hash, '') !~ c_hash OR coalesce(p_manifest_hash, '') !~ c_hash
     OR coalesce(p_lock_hash, '') !~ c_hash OR coalesce(p_graph_hash, '') !~ c_hash
     OR coalesce(p_compile_product_hash, '') !~ c_hash
     OR (p_forecast_hash IS NOT NULL AND p_forecast_hash !~ c_hash)
     OR coalesce(p_version, '') !~ '^[0-9]+\.[0-9]+$'
     OR coalesce(p_renderer_version, 0) < 1 OR coalesce(p_scope_width, 0) < 1
     OR coalesce(p_silence_bound_s, 0) < 1 OR coalesce(p_reconcile_interval_s, 0) < 1
     OR coalesce(p_admission_batch, 0) < 1
     OR p_fairness IS DISTINCT FROM 'by_address'
     OR coalesce(p_scheduler, '') = '' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'seal_invalid',
      DETAIL = json_build_object('run_id', p_run_id, 'guard', 1)::text;
  END IF;
  -- Guard 2.
  IF coalesce(p_short_code, '') !~ '^[0-9A-HJKMNP-TV-Z]{6,12}$' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'seal_invalid',
      DETAIL = json_build_object('run_id', p_run_id, 'guard', 2)::text;
  END IF;
  -- Guard 3.
  IF p_blobs IS NULL OR NOT (p_blobs @> ARRAY[p_document_hash, p_plan_hash, p_compile_product_hash]) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'seal_invalid',
      DETAIL = json_build_object('run_id', p_run_id, 'guard', 3)::text;
  END IF;
  -- Guard 4: bytes, then rows.
  FOREACH v_blob IN ARRAY p_blobs LOOP
    IF NOT coalesce(mission_control.blob_present(mission_control.current_tenant(), v_blob), false) THEN
      RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'blob_missing',
        DETAIL = json_build_object('hash', v_blob)::text;
    END IF;
  END LOOP;
  -- Guard 5.
  IF jsonb_typeof(p_actor_chain) IS DISTINCT FROM 'array' OR jsonb_array_length(p_actor_chain) < 1
     OR jsonb_typeof(p_authority) IS DISTINCT FROM 'object' OR p_subject_id IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'seal_invalid',
      DETAIL = json_build_object('run_id', p_run_id, 'guard', 5)::text;
  END IF;
  -- Guard 6.
  IF p_graph IS NULL
     OR 'sha256:' || encode(sha256(convert_to(p_graph, 'UTF8')), 'hex') <> p_graph_hash
     OR jsonb_typeof(p_stage_configurations) IS DISTINCT FROM 'object'
     OR jsonb_path_exists(p_stage_configurations,
          '$.* ? (@.type() != "string" || !(@ like_regex "^sha256:[0-9a-f]{64}$"))')
     OR jsonb_typeof(p_inputs) IS DISTINCT FROM 'array'
     OR jsonb_path_exists(p_inputs,
          '$[*] ? (@.type() != "object" || !exists(@.name) || !exists(@.hash) || !exists(@.size) || !exists(@.media_type))') THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'seal_invalid',
      DETAIL = json_build_object('run_id', p_run_id, 'guard', 6)::text;
  END IF;
  -- Guard 7: one wide bound against a defect.
  IF p_lapses_at IS NULL OR p_lapses_at <= now() OR p_lapses_at > now() + interval '366 days' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'lapses_at_too_late',
      DETAIL = json_build_object('lapses_at', p_lapses_at)::text;
  END IF;


  -- Write 0.
  PERFORM pg_advisory_xact_lock(hashtextextended(p_workflow_id::text, 4));
  -- Write 1: the first seal stands.
  SELECT jsonb_build_object('run_id', c.run_id, 'approval_id', a.id, 'short_code', a.short_code,
           'configuration_hash', c.hash, 'plan_hash', c.plan_hash, 'created', false)
  INTO v_result
  FROM mission_control.effective_run_configuration c
  LEFT JOIN mission_control.approval a ON a.run_id = c.run_id AND a.kind = 'one_start'
  WHERE c.run_id = p_run_id;
  IF v_result IS NOT NULL THEN
    RETURN v_result;
  END IF;
  -- Guard 8 follows the repeat test so a repeated submit keeps its first seal.
  SELECT mission_control.lock_moved(mission_control.current_tenant(),
      CASE WHEN p_authority->>'grant' = 'scoped' THEN (p_actor_chain->-1->>'principal')::uuid ELSE p_owner END,
      l.entries)
    INTO STRICT v_moved FROM mission_control.lock l
    WHERE l.tenant_id = mission_control.current_tenant() AND l.hash = p_lock_hash;
  IF v_moved <> '[]'::jsonb THEN
    RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'CATALOG_MOVED',
      DETAIL = json_build_object('reason', NULL, 'moved', v_moved)::text;
  END IF;
  -- Write 2.
  IF EXISTS (SELECT 1 FROM mission_control.approval WHERE short_code = p_short_code AND state = 'pending') THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'short_code_taken',
      DETAIL = json_build_object('short_code', p_short_code)::text;
  END IF;
  -- Write 3.
  PERFORM mission_control.open_workflow(p_workflow_id, p_owner);
  -- Write 4.
  INSERT INTO mission_control.effective_run_configuration (run_id, tenant_id, workflow_id, version, hash,
    stable_hash, per_run_hash, document_hash, plan_hash, renderer_version, manifest_hash, lock_hash,
    check_result_id, graph_hash, compile_product_hash, forecast_hash, scheduler, scope_width, silence_bound_s,
    reconcile_interval_s, admission_batch, fairness, graph, stage_configurations, inputs, blobs, sealed_at,
    sealed_by)
  VALUES (p_run_id, mission_control.current_tenant(), p_workflow_id, p_version, p_hash, p_stable_hash,
    p_per_run_hash, p_document_hash, p_plan_hash, p_renderer_version, p_manifest_hash, p_lock_hash,
    p_check_result_id, p_graph_hash, p_compile_product_hash, p_forecast_hash, p_scheduler, p_scope_width,
    p_silence_bound_s, p_reconcile_interval_s, p_admission_batch, p_fairness, p_graph, p_stage_configurations,
    p_inputs, p_blobs, now(), p_subject_id);
  INSERT INTO mission_control.run_memory_policy VALUES(mission_control.current_tenant(), p_run_id,
    coalesce((p_audit_inputs->>'memory_enabled')::boolean,true) AND NOT EXISTS(
      SELECT 1 FROM mission_control.run_memory_policy p WHERE p.run_id=p_parent_run_id AND NOT p.enabled));
  -- Write 5 (calls: 05-engine).
  PERFORM mission_control.create_pending_run(p_run_id, p_workflow_id, p_hash, p_parent_run_id, p_root_run_id);
  -- Write 6.
  -- reading: write 2's check is serialised only per workflow (write 0), so a seal of another workflow can take
  -- the short code between write 2 and here; the unique key's violation is then raised as write 2's
  -- MC499 short_code_taken, so that the handler draws again and no 23505 rises
  BEGIN
    INSERT INTO mission_control.approval (id, tenant_id, kind, state, workflow_id, run_id, configuration_hash,
      plan_hash, renderer_version, short_code, opened_at, opened_by, lapses_at, required, approvals, request_id)
    VALUES (p_approval_id, mission_control.current_tenant(), 'one_start', 'pending', p_workflow_id, p_run_id,
      p_hash, p_plan_hash, p_renderer_version, p_short_code, now(), p_subject_id, p_lapses_at,
      '{"1": 1}'::jsonb, '[]'::jsonb, p_request_id);
  EXCEPTION WHEN unique_violation THEN
    GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
    IF v_constraint = 'approval_pending_short_code' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'short_code_taken',
        DETAIL = json_build_object('short_code', p_short_code)::text;
    END IF;
    RAISE;
  END;
  -- Write 7 (calls: 07-record).
  FOREACH v_blob IN ARRAY p_blobs LOOP
    PERFORM mission_control.use_blob(mission_control.current_tenant(), v_blob, 'effective_run_configuration', p_run_id::text);
  END LOOP;
  -- Write 8.
  PERFORM mission_control.write_audit_row(p_audit_id, p_operation, p_request_id, p_subject_id, p_actor_chain,
    p_authority, NULL, NULL, NULL, 'sealed', p_audit_inputs, NULL);
  -- Write 9 (calls: 07-record).
  PERFORM mission_control.append_event(p_run_id, '', 'launch.waiting', '', 0,
    jsonb_build_object('approval', p_approval_id));
  v_result := jsonb_build_object('run_id', p_run_id, 'approval_id', p_approval_id, 'short_code', p_short_code,
    'configuration_hash', p_hash, 'plan_hash', p_plan_hash, 'created', true);
  -- Write 10, the last statement (calls: 05-engine).
  UPDATE mission_control.run_journal SET position = mission_control.take_positions(p_run_id, 1)
  WHERE run_id = p_run_id AND tx = txid_current() AND position IS NULL;
  RETURN v_result;
END
$$;
