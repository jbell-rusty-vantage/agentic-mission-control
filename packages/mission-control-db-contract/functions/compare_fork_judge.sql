CREATE FUNCTION mission_control.compare_fork_judge(p_left uuid,p_right uuid,p_snapshot uuid,p_actor uuid,p_judge uuid,p_left_output uuid,p_right_output uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE g_ fork_group%ROWTYPE; id_ uuid; snap_ jsonb; cutoff_ bigint; prefix_ numeric; left_ numeric; right_ numeric;
  judge_ numeric := 0; verdict_ record; left_ref_ output_revision%ROWTYPE; right_ref_ output_revision%ROWTYPE;
  expected_ text; inputs_ jsonb; judge_stage_ jsonb; jpos_ bigint; jr_ run%ROWTYPE; evaluator_ jsonb; producer_ uuid;
BEGIN
 SELECT g.* INTO g_ FROM fork_group g JOIN fork_line l ON l.group_id=g.id JOIN fork_line r ON r.group_id=g.id
   WHERE l.run_id=p_left AND r.run_id=p_right AND l.run_id<>r.run_id AND g.tenant_id=current_tenant();
 IF NOT FOUND OR NOT record_permitted(g_.source_run,p_actor,'') OR NOT record_permitted(p_left,p_actor,'')
   OR NOT record_permitted(p_right,p_actor,'') THEN RETURN NULL; END IF;
 IF p_snapshot IS NOT NULL THEN
  SELECT id,snapshot INTO id_,snap_ FROM fork_comparison WHERE id=p_snapshot AND left_run=p_left AND right_run=p_right AND group_id=g_.id;
  IF NOT FOUND OR (snap_ ? 'judge' AND NOT record_permitted((snap_#>>'{judge,run}')::uuid,p_actor,'')) THEN RETURN NULL; END IF;
 ELSE
  PERFORM id FROM run WHERE id IN (g_.source_run,p_left,p_right,p_judge) ORDER BY id FOR SHARE;
  IF p_judge IS NOT NULL THEN
   SELECT * INTO jr_ FROM run WHERE id=p_judge AND tenant_id=g_.tenant_id AND accepted AND sponsor_id=g_.actor;
   IF NOT FOUND OR NOT record_permitted(p_judge,p_actor,'') OR p_judge IN (g_.source_run,p_left,p_right)
     THEN RETURN NULL; END IF;
   SELECT o.* INTO left_ref_ FROM output_revision o JOIN accepted_head_history h USING(revision_id)
     WHERE o.revision_id=p_left_output AND o.run_id=p_left AND h.run_id=p_left LIMIT 1;
   SELECT o.* INTO right_ref_ FROM output_revision o JOIN accepted_head_history h USING(revision_id)
     WHERE o.revision_id=p_right_output AND o.run_id=p_right AND h.run_id=p_right LIMIT 1;
   IF left_ref_.revision_id IS NULL OR right_ref_.revision_id IS NULL THEN RETURN NULL; END IF;
   SELECT inputs,graph::jsonb->'stages'->(graph::jsonb#>>'{order,0}') INTO inputs_,judge_stage_
     FROM effective_run_configuration WHERE run_id=p_judge AND jsonb_array_length(graph::jsonb->'order')=1;
   expected_ := 'sha256:'||encode(sha256(convert_to(p_left_output::text||'|'||p_right_output::text,'UTF8')),'hex');
   IF NOT FOUND OR judge_stage_#>>'{kind_fields,role}' IS DISTINCT FROM 'judge'
      OR NOT inputs_ @> jsonb_build_array(jsonb_build_object('name','subject','hash',expected_),
        jsonb_build_object('name','left','hash',left_ref_.hash),jsonb_build_object('name','right','hash',right_ref_.hash))
      THEN RETURN NULL; END IF;
   SELECT o.revision_id,o.hash,o.stated INTO verdict_ FROM accepted_head_history h JOIN output_revision o USING(revision_id)
     WHERE h.run_id=p_judge AND o.stated ? 'assessment' ORDER BY h.decision_tx DESC LIMIT 1;
   IF NOT FOUND THEN RETURN NULL; END IF;
   SELECT document::jsonb->'body' INTO evaluator_ FROM catalog_item WHERE tenant_id=g_.tenant_id
     AND ref=judge_stage_#>>'{environment,values,model,value}' AND hash=verdict_.stated#>>'{assessment,evaluator}';
   IF NOT FOUND THEN RETURN NULL; END IF;
   FOR producer_ IN WITH RECURSIVE lineage(revision_id) AS (
       SELECT unnest(ARRAY[p_left_output,p_right_output])
       UNION
       SELECT parent.revision_id FROM lineage x JOIN output_revision rev USING(revision_id)
       JOIN unit_attempt a ON (a.run_id,a.address,a.attempt)=(rev.run_id,rev.address,rev.attempt)
       CROSS JOIN LATERAL jsonb_array_elements(a.plan->'entries') binding
       CROSS JOIN LATERAL jsonb_array_elements(binding->'sources') source
       JOIN output_revision parent ON parent.revision_id=CASE WHEN source->>'revision_id' ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' THEN (source->>'revision_id')::uuid END AND parent.tenant_id=g_.tenant_id
     )
     SELECT revision_id FROM lineage
   LOOP
     IF EXISTS (SELECT 1 FROM output_revision rev
       JOIN unit u ON (u.run_id,u.address)=(rev.run_id,rev.address) AND u.kind='agent'
       JOIN effective_run_configuration cfg ON cfg.run_id=u.run_id
       LEFT JOIN catalog_item m ON m.tenant_id=g_.tenant_id AND m.ref=(cfg.graph::jsonb->'stages'->u.stage)#>>'{environment,values,model,value}'
       WHERE rev.revision_id=producer_ AND (m.ref IS NULL OR coalesce(evaluator_->>'vendor',evaluator_->>'base_url') IS NOT DISTINCT FROM
         coalesce(m.document::jsonb#>>'{body,vendor}',m.document::jsonb#>>'{body,base_url}')
         OR coalesce(evaluator_->>'family',evaluator_->>'model') IS NOT DISTINCT FROM
         coalesce(m.document::jsonb#>>'{body,family}',m.document::jsonb#>>'{body,model}'))
     ) THEN RETURN NULL; END IF;
   END LOOP;
   SELECT position INTO jpos_ FROM run WHERE id=p_judge;
  END IF;
  SELECT posting_watermark INTO cutoff_ FROM sponsor_money_account WHERE payer=g_.actor AND tenant_id=g_.tenant_id FOR SHARE;
  SELECT coalesce(sum(amount_usd) FILTER(WHERE run_id=g_.source_run AND position<=(g_.plan#>>'{source,position}')::bigint),0),
    coalesce(sum(amount_usd) FILTER(WHERE run_id=p_left),0),coalesce(sum(amount_usd) FILTER(WHERE run_id=p_right),0)
    INTO prefix_,left_,right_ FROM money_posting WHERE tenant_id=g_.tenant_id AND payer=g_.actor AND watermark<=cutoff_;
  IF p_judge IS NOT NULL THEN
    SELECT coalesce(sum(amount_usd),0) INTO judge_ FROM money_posting WHERE run_id=p_judge
      AND payer=g_.actor AND tenant_id=g_.tenant_id AND watermark<=cutoff_ AND position<=jpos_;
  END IF;
  SELECT jsonb_build_object('split',g_.plan->'source','generation',g_.generation,'selected',g_.selected,
   'watermark',cutoff_,'payer',g_.actor,'currency','USD','prefix_actual',prefix_,'left_actual',left_,
   'right_actual',right_,'total',prefix_+left_+right_+judge_,'source_cutoff',(g_.plan#>>'{source,position}')::bigint,
   'source_elapsed_seconds',(SELECT extract(epoch FROM e.recorded_at-r0.started_at) FROM run r0 JOIN entry e ON e.run_id=r0.id
     WHERE r0.id=g_.source_run AND e.position=(g_.plan#>>'{source,position}')::bigint),
   'estimates',(SELECT jsonb_object_agg(v->>'name',v->'incremental_estimate') FROM jsonb_array_elements(g_.plan->'variants') v),'subtotal',prefix_+left_+right_,'lines',jsonb_agg(jsonb_build_object('run',r.id,'name',l.name,
   'position',r.position,'allocated',l.allocation_usd,'unspent',l.allocation_usd-CASE WHEN r.id=p_left THEN left_ ELSE right_ END,'elapsed_seconds',extract(epoch FROM coalesce(r.ended_at,now())-r.started_at),
   'outputs',(SELECT coalesce(jsonb_agg(jsonb_build_object('address',q.address,'output',q.output,'revision',q.revision_id,'hash',q.hash)
     ORDER BY q.address,q.output),'[]') FROM (SELECT DISTINCT ON(h.address,h.output) h.address,h.output,h.revision_id,o.hash
     FROM accepted_head_history h JOIN output_revision o USING(revision_id) JOIN run_journal j ON j.run_id=h.run_id AND j.tx=h.decision_tx
       AND (j.kind='decision' OR j.event_type='output.edited') WHERE h.run_id=r.id ORDER BY h.address,h.output,j.position DESC) q))
    ORDER BY l.name)) INTO snap_ FROM run r JOIN fork_line l ON l.run_id=r.id WHERE r.id IN (p_left,p_right);
  IF p_judge IS NOT NULL THEN snap_ := snap_ || jsonb_build_object('judge_actual',judge_,'judge',jsonb_build_object(
    'run',p_judge,'position',jpos_,'elapsed_seconds',extract(epoch FROM jr_.ended_at-jr_.started_at),
    'revision',verdict_.revision_id,'hash',verdict_.hash,'assessment',verdict_.stated->'assessment','left',p_left_output,'right',p_right_output)); END IF;
  INSERT INTO fork_comparison(tenant_id,group_id,left_run,right_run,snapshot) VALUES(g_.tenant_id,g_.id,p_left,p_right,snap_) RETURNING id INTO id_;
 END IF;
 RETURN jsonb_build_object('state','available','snapshot_ref',id_,'snapshot',snap_);
END $$;
