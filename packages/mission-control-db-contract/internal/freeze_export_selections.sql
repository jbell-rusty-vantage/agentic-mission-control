-- Runs in the terminal transaction, after the journal has been numbered, and again when a person chooses a
-- line that had already ended. A line forked at a reviewed snapshot freezes its parent's revisions, verified
-- against the parent's signed resolution at the review position.
CREATE FUNCTION mission_control.freeze_export_selections(p_run uuid,p_complete jsonb) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE r_ run%ROWTYPE; graph_ jsonb; exp_ jsonb; dest_ jsonb; frozen_ jsonb;
 rev_ output_revision%ROWTYPE; claims_ uuid; origin_ uuid; prior_ text; seq_ bigint;
 source_ uuid; review_ text; round_ integer; cutoff_ bigint;
BEGIN
 SELECT * INTO r_ FROM run WHERE id=p_run AND tenant_id=current_tenant() AND status='ended' AND accepted;
 IF NOT FOUND OR NOT selected_effect_line(p_run) THEN RETURN; END IF;
 SELECT graph::jsonb INTO graph_ FROM effective_run_configuration WHERE run_id=p_run;
 IF NOT jsonb_path_exists(graph_,'$.exports[*].publish[*]') THEN RETURN; END IF;
 -- This installation's delivery scope requires a person start of this exact configuration.
 IF NOT EXISTS (SELECT FROM launch_decision d JOIN approval a ON a.id=d.approval_id
   WHERE d.run_id=p_run AND d.kind='person' AND a.state='used' AND a.configuration_hash=r_.configuration_hash)
 THEN RETURN; END IF;
 PERFORM 1 FROM workflow WHERE id=r_.workflow_id FOR UPDATE;
 SELECT g.source_run,g.plan#>>'{source,address}',(g.plan#>>'{source,generation}')::integer,(g.plan#>>'{source,position}')::bigint
   INTO source_,review_,round_,cutoff_ FROM fork_line l JOIN fork_group g ON g.id=l.group_id
   WHERE l.tenant_id=r_.tenant_id AND l.run_id=p_run AND g.plan#>>'{source,point,kind}'='reviewed snapshot';
 FOR exp_ IN SELECT value FROM jsonb_array_elements(graph_->'exports') LOOP
   frozen_:=p_complete->'reviewed_exports'->(exp_->>'name');
   IF frozen_ IS NULL OR jsonb_array_length(coalesce(frozen_->'guards','[]'))=0 THEN CONTINUE; END IF;
   SELECT o.* INTO STRICT rev_ FROM output_revision o WHERE o.tenant_id=r_.tenant_id
     AND (o.run_id=p_run OR (source_ IS NOT NULL AND EXISTS(SELECT FROM accepted_head_history h WHERE h.run_id=p_run
       AND h.revision_id=o.revision_id AND h.address=o.address AND h.output=o.output)))
     AND o.revision_id=(frozen_->>'revision_id')::uuid AND o.hash=frozen_->>'hash'
     AND o.address=exp_->>'source' AND o.output=exp_->>'output';
   -- A loop's projected output has a distinct revision. Follow its sealed winning binding. A person's
   -- reviewed edit of that output is its own origin: the person, not the winning iteration, wrote it.
   SELECT CASE WHEN e.facts ? 'edited_parent' THEN rev_.revision_id
     ELSE coalesce((a.plan#>>ARRAY['loop_selection',rev_.output,'revision_id'])::uuid,rev_.revision_id) END
     INTO STRICT origin_ FROM unit_attempt a JOIN entry e ON e.id=rev_.revision_id
     WHERE a.run_id=rev_.run_id AND a.address=rev_.address AND a.attempt=rev_.attempt;
   IF NOT EXISTS(SELECT FROM output_revision v WHERE v.tenant_id=r_.tenant_id AND v.run_id=rev_.run_id
     AND v.revision_id=origin_ AND v.hash=rev_.hash) THEN RAISE EXCEPTION 'Export origin mismatch'; END IF;
   FOR dest_ IN SELECT value FROM jsonb_array_elements(exp_->'publish') LOOP
     claims_:=NULL;
     IF dest_->>'claims' IS NOT NULL THEN
       SELECT h.revision_id INTO claims_ FROM accepted_head_history h JOIN run_journal j
        ON j.run_id=h.run_id AND j.tx=h.decision_tx AND (j.kind='decision' OR j.event_type='output.edited')
        WHERE h.run_id=p_run AND h.address=split_part(dest_->>'claims','.',1)
        AND h.output=split_part(dest_->>'claims','.',2) ORDER BY j.position DESC LIMIT 1;
       IF claims_ IS NULL AND source_ IS NOT NULL THEN
         SELECT h.revision_id INTO claims_ FROM accepted_head_history h JOIN output_revision o
           ON o.revision_id=h.revision_id AND o.run_id<>h.run_id
           WHERE h.run_id=p_run AND h.address=split_part(dest_->>'claims','.',1)
           AND h.output=split_part(dest_->>'claims','.',2) ORDER BY h.decision_tx DESC LIMIT 1;
       END IF;
       IF claims_ IS NULL THEN CONTINUE; END IF;
     END IF;
     -- Verify each signed act and both subjects against the resolution retained by the person desk.
     IF EXISTS (SELECT FROM jsonb_array_elements(frozen_->'guards') g
       WHERE NOT EXISTS (SELECT FROM checkpoint_resolution cr JOIN unit u
         ON u.run_id=p_run AND u.address=cr.address AND u.status='accepted'
         WHERE (cr.run_id=p_run OR (cr.run_id=source_ AND cr.address=review_ AND cr.round=round_
             AND (cr.receipt->>'position')::bigint=cutoff_ AND EXISTS(SELECT FROM review_point rp
               WHERE rp.tenant_id=r_.tenant_id AND rp.run_id=source_ AND rp.address=cr.address AND rp.round=cr.round
               AND rp.position=cutoff_ AND rp.act::text=cr.receipt->>'act' AND rp.packet_hash=cr.receipt->>'packet_hash'
               AND rp.revisions=u.expansion#>'{signed_review,revisions}')))
           AND cr.address=g->>'checkpoint' AND cr.round=(g->>'round')::int
           AND cr.receipt->>'act'=g->>'act' AND cr.receipt->>'packet_hash'=g->>'packet_hash'
           AND u.expansion#>>'{signed_review,act}'=g->>'act'
           AND (u.expansion#>'{signed_review,revisions}') ? rev_.revision_id::text
           AND (claims_ IS NULL OR (u.expansion#>'{signed_review,revisions}') ? claims_::text)))
       THEN CONTINUE; END IF;
     -- The approval names one predecessor even when another run finishes before this one.
     SELECT i#>>'{selected,hash}' INTO prior_ FROM effective_run_configuration cfg
       CROSS JOIN LATERAL jsonb_array_elements(cfg.inputs) i
       WHERE cfg.run_id=p_run AND i->>'name'='@previous-export:'||(exp_->>'name');
     IF NOT FOUND THEN
       -- Configurations sealed on 1.6.51 retain their original comparison rule.
       SELECT hash INTO prior_ FROM export_selection WHERE tenant_id=r_.tenant_id AND workflow_id=r_.workflow_id
         AND export_name=exp_->>'name' AND target=dest_->>'target' AND pin=dest_->>'pin' ORDER BY seq DESC LIMIT 1;
     END IF;
     INSERT INTO export_selection(tenant_id,run_id,workflow_id,export_name,target,pin,effect,effect_hash,
       revision_id,origin_revision_id,claims_id,terminal_position,sponsor_id,guards,hash,changed)
       VALUES(r_.tenant_id,p_run,r_.workflow_id,exp_->>'name',dest_->>'target',dest_->>'pin',dest_->>'effect',
       dest_->>'effect_hash',rev_.revision_id,origin_,claims_,r_.position,r_.sponsor_id,frozen_->'guards',
       rev_.hash,rev_.hash IS DISTINCT FROM prior_)
       ON CONFLICT(tenant_id,run_id,export_name,target) DO NOTHING RETURNING seq INTO seq_;
     IF seq_ IS NOT NULL AND (rev_.hash IS DISTINCT FROM prior_ OR NOT (dest_->>'changed_only')::boolean) THEN
       INSERT INTO export_delivery(tenant_id,selection) VALUES(r_.tenant_id,seq_);
     END IF;
   END LOOP;
 END LOOP;
END $$;
