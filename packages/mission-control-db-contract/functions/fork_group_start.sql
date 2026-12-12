-- All approvals, allocations, origin checkpoints and destination starts share a transaction.
CREATE FUNCTION mission_control.fork_group_start(p_ref uuid,p_hash text,p_actor uuid,p_operation text,p_start_operation text,p_act uuid,p_key uuid,
 p_signed jsonb,p_plan_text text,p_launches jsonb,p_chain jsonb,p_authority jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE preview_ fork_preview%ROWTYPE; group_ fork_group%ROWTYPE; c_ effective_run_configuration%ROWTYPE;
 d_ effective_run_configuration%ROWTYPE; account_ run_money_account%ROWTYPE; plan_ jsonb; src_ jsonb; line_ jsonb;
 variant_ jsonb; out_ jsonb:='[]'; grant_ jsonb; copy_ jsonb; amount_ numeric; required_ numeric; available_ numeric;
 call_ jsonb; point_ jsonb; target_ uuid; t_ uuid:=current_tenant(); reviewed_ boolean;
BEGIN
 SELECT * INTO preview_ FROM fork_preview WHERE tenant_id=t_ AND id=p_ref FOR UPDATE;
 IF NOT FOUND OR NOT steering_authorized(preview_.run_id,p_actor,p_operation) OR NOT record_permitted(preview_.run_id,p_actor,'')
   OR p_hash<>preview_.plan_hash OR NOT EXISTS(SELECT 1 FROM person_page_act WHERE id=p_act AND tenant_id=t_
     AND person=p_actor AND passkey=p_key AND operation=p_operation AND expires_at>now()
     AND fields=jsonb_build_object('plan_ref',p_ref,'plan_hash',p_hash,'destinations',p_signed)) THEN RETURN NULL; END IF;
 SELECT * INTO group_ FROM fork_group WHERE id=p_ref;
 IF FOUND THEN
   IF group_.signed_destinations IS DISTINCT FROM p_signed THEN RETURN jsonb_build_object('state','conflict'); END IF;
   RETURN jsonb_build_object('state','started','group',p_ref,'destinations',p_signed,'starts',(SELECT jsonb_agg(jsonb_build_object('run_id',l.run_id,'origin',l.point_copy) ORDER BY l.name) FROM fork_line l WHERE l.group_id=p_ref));
 END IF;
 IF preview_.expires_at<=now() OR 'sha256:'||encode(sha256(convert_to(p_plan_text,'UTF8')),'hex')<>p_hash THEN
   RETURN jsonb_build_object('state','stale_plan'); END IF;
 plan_:=p_plan_text::jsonb;src_:=plan_->'source';point_:=src_#>'{point,handle}';
 IF src_->>'run_id'<>preview_.run_id::text OR jsonb_typeof(p_signed)<>'array'
    OR jsonb_array_length(p_signed)<>jsonb_array_length(plan_->'variants') THEN RETURN jsonb_build_object('state','invalid');END IF;
 PERFORM 1 FROM run WHERE id=preview_.run_id FOR UPDATE;
 -- A reviewed snapshot is restored from its review point, never from a provider thread. Once the source line
 -- has frozen a publication there is nothing left to choose between, so it is refused.
 reviewed_:=src_#>>'{point,kind}'='reviewed snapshot';
 IF reviewed_ THEN
   IF NOT EXISTS(SELECT FROM review_point WHERE tenant_id=t_ AND run_id=preview_.run_id AND address=src_->>'address'
       AND round=(src_->>'generation')::integer AND position=(src_->>'position')::bigint
       AND act::text=src_#>>'{point,act}' AND packet_hash=src_#>>'{point,packet_hash}') THEN
     RETURN jsonb_build_object('state','point_unavailable','code','MCF04'); END IF;
   IF EXISTS(SELECT FROM export_selection WHERE tenant_id=t_ AND run_id=preview_.run_id) THEN
     RETURN jsonb_build_object('state','source_published'); END IF;
 END IF;
 IF EXISTS(SELECT FROM effect_invocation WHERE run_id=preview_.run_id AND address IN
     (SELECT x->>'address' FROM jsonb_array_elements(plan_->'frontier') x)) THEN
   RETURN jsonb_build_object('state','effect_already_started'); END IF;
 SELECT * INTO STRICT c_ FROM effective_run_configuration WHERE run_id=preview_.run_id;
 PERFORM 1 FROM sponsor_money_account WHERE tenant_id=t_ AND payer=p_actor FOR UPDATE;
 SELECT * INTO account_ FROM run_money_account WHERE run_id=preview_.run_id AND payer=p_actor FOR UPDATE;
 IF NOT FOUND THEN RETURN jsonb_build_object('state','funding_required'); END IF;
 SELECT sum((v#>>'{allocation,USD}')::numeric) INTO required_ FROM jsonb_array_elements(plan_->'variants') v;
 SELECT account.maximum_usd - coalesce((SELECT sum(CASE WHEN r.status='ended' THEN
    (SELECT coalesce(sum(m.amount_usd),0) FROM money_posting m WHERE m.run_id=a.run_id)
    ELSE a.maximum_usd END) FROM run_money_account a JOIN run r ON r.id=a.run_id WHERE a.payer=p_actor),0)
    INTO available_ FROM sponsor_money_account account WHERE tenant_id=t_ AND payer=p_actor;
 IF required_>available_ THEN RETURN jsonb_build_object('state','budget_wait','available_usd',available_,'required_usd',required_); END IF;
 FOR variant_ IN SELECT v FROM jsonb_array_elements(plan_->'variants') v ORDER BY v->>'name' LOOP
   SELECT x INTO line_ FROM jsonb_array_elements(p_signed) x WHERE x->>'name'=variant_->>'name';
   IF line_ IS NULL OR line_->>'diff_hash' IS DISTINCT FROM variant_->>'diff_hash' THEN RETURN jsonb_build_object('state','wrong_diff'); END IF;
   target_:=(line_->>'run_id')::uuid;
   SELECT ec.* INTO d_ FROM effective_run_configuration ec JOIN run r ON r.id=ec.run_id WHERE r.status='pending' AND r.id=target_
     AND ec.tenant_id=t_ AND ec.workflow_id=c_.workflow_id AND ec.hash=line_->>'configuration_hash' FOR UPDATE OF r;
   IF NOT FOUND OR (d_.graph::jsonb#>>'{ceilings,run_usd_micros}')::bigint IS DISTINCT FROM
       ((variant_#>>'{allocation,USD}')::numeric*1000000)::bigint OR d_.stage_configurations IS DISTINCT FROM c_.stage_configurations OR d_.graph::jsonb#-'{ceilings,run_usd_micros}'
      IS DISTINCT FROM c_.graph::jsonb#-'{ceilings,run_usd_micros}' OR d_.lock_hash<>c_.lock_hash OR d_.scheduler<>c_.scheduler
      OR NOT EXISTS(SELECT 1 FROM approval WHERE run_id=target_ AND configuration_hash=d_.hash AND tenant_id=t_
           AND state='approved' AND answered_by=p_actor AND answer='yes' AND lapses_at>now())
     THEN RETURN jsonb_build_object('state','pending_authority_required');END IF;
 END LOOP;
 INSERT INTO fork_group(tenant_id,id,source_run,actor,act,plan_hash,plan,signed_destinations)
   VALUES(t_,p_ref,preview_.run_id,p_actor,p_act,p_hash,plan_,p_signed);
 FOR variant_ IN SELECT v FROM jsonb_array_elements(plan_->'variants') v ORDER BY v->>'name' LOOP
   SELECT x INTO STRICT line_ FROM jsonb_array_elements(p_signed) x WHERE x->>'name'=variant_->>'name';
   target_:=(line_->>'run_id')::uuid;amount_:=(variant_#>>'{allocation,USD}')::numeric;
   SELECT x INTO STRICT call_ FROM jsonb_array_elements(p_launches) x WHERE x->>'run_id'=target_::text;
   INSERT INTO fork_line VALUES(t_,target_,p_ref,variant_->>'name',amount_,'{}');
   grant_:=start_run(target_,(call_->>'decision')::uuid,p_start_operation,(call_->>'audit')::uuid,p_actor,p_chain,p_authority,call_->>'request');
   IF grant_->>'sponsor_id' IS DISTINCT FROM p_actor::text THEN RAISE EXCEPTION 'fork launch payer changed'; END IF;
   UPDATE run_money_account SET maximum_usd=amount_ WHERE run_id=target_ AND payer=p_actor;
   IF NOT FOUND THEN PERFORM open_run_money(target_,p_actor,(amount_*1000000)::bigint); END IF;
   IF reviewed_ THEN
     copy_:=jsonb_build_object('restore_level','reviewed snapshot','run_id',preview_.run_id,'address',src_->>'address',
       'round',(src_->>'generation')::integer,'position',(src_->>'position')::bigint);
   ELSE
     copy_:=restore_fork_point(preview_.run_id,src_->>'address',(src_->>'attempt')::integer,(src_->>'generation')::integer,
        point_->>'thread_id',point_->>'checkpoint_ns',point_->>'checkpoint_id',1,call_->>'thread',target_,1);
   END IF;
   UPDATE fork_line SET point_copy=copy_ WHERE run_id=target_;
   PERFORM link_fork_heads(target_);
   out_:=out_||jsonb_build_array(line_||jsonb_build_object('origin',copy_,'start',grant_));
 END LOOP;
 RETURN jsonb_build_object('state','started','group',p_ref,'destinations',p_signed,'starts',out_);
END $$;
