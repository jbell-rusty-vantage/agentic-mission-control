-- Reserve a child of one concrete, current calling attempt and activate it under its parent's authority.
CREATE FUNCTION mission_control.start_covered_call(p_run_id uuid, p_address text, p_attempt integer,
  p_plan_hash text, p_configuration_hash text, p_child uuid, p_decision uuid, p_operation text, p_audit uuid,
  p_document_hash text, p_plan_blob text, p_per_run_hash text, p_hash text, p_inputs jsonb)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE
  tenant uuid := mission_control.current_tenant();
  parent mission_control.run%ROWTYPE;
  authority_row mission_control.launch_decision%ROWTYPE;
  source_config mission_control.effective_run_configuration%ROWTYPE;
  parent_config mission_control.effective_run_configuration%ROWTYPE;
  pin mission_control.catalog_item%ROWTYPE;
  calling mission_control.unit%ROWTYPE;
  sealed mission_control.unit_attempt%ROWTYPE;
  source_body jsonb; memory_source uuid;
  bound_inputs jsonb;
  child uuid;
  blob_hash text;
  decision jsonb;
  caller_environment jsonb;
BEGIN
  SELECT * INTO STRICT parent FROM mission_control.run WHERE id=p_run_id AND tenant_id=tenant FOR UPDATE;
  SELECT callee_run_id INTO child FROM mission_control.stage_call
    WHERE run_id=p_run_id AND address=p_address AND attempt=p_attempt;
  IF FOUND THEN
    IF child IS DISTINCT FROM p_child OR NOT EXISTS (
      SELECT 1 FROM mission_control.unit_attempt a
      JOIN mission_control.effective_run_configuration c ON c.run_id=child
      JOIN mission_control.launch_decision d ON d.run_id=child
      WHERE a.run_id=p_run_id AND a.address=p_address AND a.attempt=p_attempt
      AND a.plan_hash=p_plan_hash AND a.configuration_hash=p_configuration_hash AND d.id=p_decision
      AND c.document_hash=p_document_hash AND c.plan_hash=p_plan_blob AND c.per_run_hash=p_per_run_hash
      AND c.hash=p_hash AND c.inputs=p_inputs
    ) THEN RAISE EXCEPTION USING ERRCODE='MC599', MESSAGE='covered_replay_mismatch'; END IF;
    RETURN child;
  END IF;
  SELECT * INTO STRICT calling FROM mission_control.unit WHERE run_id=p_run_id AND address=p_address FOR UPDATE;
  SELECT * INTO STRICT sealed FROM mission_control.unit_attempt
    WHERE run_id=p_run_id AND address=p_address AND attempt=p_attempt;
  IF parent.status <> 'active' OR calling.kind <> 'call' OR calling.status <> 'running'
    OR calling.attempt <> p_attempt OR sealed.settled_at IS NOT NULL OR sealed.plan_hash <> p_plan_hash
    OR sealed.configuration_hash <> p_configuration_hash
    OR EXISTS (SELECT 1 FROM mission_control.run_journal j WHERE j.run_id=p_run_id
               AND j.event_type='run.stop_requested')
    OR EXISTS (SELECT 1 FROM mission_control.run_prefix_stop f WHERE f.run_id=p_run_id AND (p_address=f.prefix OR starts_with(p_address,f.prefix||'/')))
    OR EXISTS (SELECT 1 FROM mission_control.stage_call s WHERE s.callee_run_id=p_run_id
               AND s.cancel_requested) THEN
    RAISE EXCEPTION USING ERRCODE='MC599', MESSAGE='covered_attempt_ineligible';
  END IF;
  SELECT * INTO STRICT parent_config FROM mission_control.effective_run_configuration WHERE run_id=p_run_id;
  SELECT i.* INTO STRICT pin FROM mission_control.lock l, jsonb_each(l.entries) e,
    mission_control.catalog_item i WHERE l.hash=parent_config.lock_hash AND l.tenant_id=tenant
    AND e.value->>'exact'=parent_config.graph::jsonb->'stages'->calling.stage->'kind_fields'->>'workflow'
    AND i.ref=e.value->>'exact' AND i.hash=e.value->>'hash' AND i.tenant_id=tenant
    AND i.kind='workflow' AND i.state='active' AND i.admitted AND i.runnable LIMIT 1;
  source_body := pin.document::jsonb->'body';
  SELECT * INTO STRICT source_config FROM mission_control.effective_run_configuration
    WHERE run_id=(source_body->>'configuration_run_id')::uuid AND tenant_id=tenant
      AND hash=source_body->>'configuration_hash' AND document_hash=source_body->>'configuration_document_hash'
      AND graph_hash=source_body->>'graph_hash' AND compile_product_hash=source_body->>'compile_product_hash';
  caller_environment := parent_config.graph::jsonb->'stages'->calling.stage->'environment'->'values';
  IF EXISTS (SELECT 1 FROM jsonb_each(source_config.graph::jsonb->'stages') t
      WHERE NOT (coalesce(caller_environment->'capabilities'->'value','[]'::jsonb)
        @> coalesce(t.value->'environment'->'values'->'capabilities'->'value','[]'::jsonb))
      OR NOT (coalesce(t.value->'environment'->'values'->'gated_tool_classes'->'value','[]'::jsonb)
        @> coalesce(caller_environment->'gated_tool_classes'->'value','[]'::jsonb))) THEN
    RAISE EXCEPTION USING ERRCODE='MC599', MESSAGE='covered_authority_widening';
  END IF;
  SELECT * INTO STRICT authority_row FROM mission_control.launch_decision
    WHERE run_id=p_run_id AND approval_id IS NOT NULL AND configuration_hash=parent.configuration_hash;

  IF EXISTS (SELECT 1 FROM jsonb_array_elements(sealed.plan->'entries') e
             WHERE jsonb_array_length(e->'sources')<>1 OR e->'sources'->0->>'hash' IS NULL
             OR e->>'select' IS NOT NULL) THEN
    RAISE EXCEPTION USING ERRCODE='MC599', MESSAGE='covered_binding_invalid';
  END IF;
  SELECT coalesce(jsonb_agg(jsonb_build_object('name',e->>'binding','hash',s->'hash',
    'size',s->'size','media_type',s->'media_type','selected',s) ORDER BY e->>'binding' COLLATE "C"),'[]'::jsonb)
    INTO bound_inputs FROM jsonb_array_elements(sealed.plan->'entries') e,
      LATERAL (SELECT e->'sources'->0 AS s) src;
  IF p_inputs IS DISTINCT FROM bound_inputs THEN
    RAISE EXCEPTION USING ERRCODE='MC599', MESSAGE='covered_input_mismatch';
  END IF;
  FOR blob_hash IN SELECT unnest(ARRAY[p_document_hash,p_plan_blob]) LOOP
    IF NOT EXISTS (SELECT 1 FROM mission_control.blob b WHERE b.tenant_id=tenant AND b.hash=blob_hash
                   AND b.state='present') THEN
      RAISE EXCEPTION USING ERRCODE='MC599', MESSAGE='covered_blob_missing';
    END IF;
  END LOOP;
  source_config.blobs := ARRAY(SELECT DISTINCT v FROM (
    SELECT unnest(ARRAY[p_document_hash,p_plan_blob,source_config.compile_product_hash]) v
    UNION ALL SELECT value FROM jsonb_each_text(source_config.stage_configurations)
    UNION ALL SELECT t->>'hash' FROM jsonb_array_elements(bound_inputs) t) refs ORDER BY v);
  memory_source := source_config.run_id;
  source_config.run_id := p_child;
  source_config.per_run_hash := p_per_run_hash;
  source_config.hash := p_hash;
  source_config.document_hash := p_document_hash;
  source_config.plan_hash := p_plan_blob;
  source_config.inputs := bound_inputs;
  source_config.sealed_at := now();
  source_config.sealed_by := p_run_id;
  INSERT INTO mission_control.effective_run_configuration SELECT source_config.*;
  INSERT INTO mission_control.run_memory_policy VALUES(tenant,p_child,NOT EXISTS(
      SELECT 1 FROM mission_control.run_memory_policy p WHERE p.run_id IN (p_run_id,memory_source) AND NOT p.enabled));
  PERFORM mission_control.create_pending_run(p_child,source_config.workflow_id,p_hash,p_run_id,parent.root_run_id);
  INSERT INTO mission_control.stage_call(tenant_id,run_id,address,attempt,callee_run_id,parent_decision_id,
      workflow_ref,workflow_hash,inputs,allocated_slots)
    VALUES(tenant,p_run_id,p_address,p_attempt,p_child,authority_row.id,pin.ref,pin.hash,bound_inputs,1);
  FOREACH blob_hash IN ARRAY source_config.blobs LOOP
    PERFORM mission_control.use_blob(tenant,blob_hash,'effective_run_configuration',p_child::text);
  END LOOP;
  decision := mission_control.start_run(p_child,p_decision,p_operation,p_audit,p_run_id,
    jsonb_build_array(jsonb_build_object('principal',p_run_id,'kind','run')),
    jsonb_build_object('grant','covered','parent_decision',authority_row.id),
    'covered:'||p_child);
  IF decision->>'decision_kind' IS DISTINCT FROM 'covered' THEN
    RAISE EXCEPTION USING ERRCODE='MC599', MESSAGE='covered_decision_missing';
  END IF;
  RETURN p_child;
END
$$;
