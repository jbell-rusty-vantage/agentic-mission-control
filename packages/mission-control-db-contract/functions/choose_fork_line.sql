-- 15 §5.2 and §9.2 step 4. One compare-and-set of the selection. A chosen line that has already ended freezes
-- its exports at its own terminal position in the same transaction; one still running freezes them as it closes.
CREATE FUNCTION mission_control.choose_fork_line(p_group uuid,p_run uuid,p_generation integer,p_actor uuid,p_operation text,p_act uuid,p_key uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE g_ fork_group%ROWTYPE; r_ run%ROWTYPE; complete_ jsonb;
BEGIN
 SELECT * INTO g_ FROM fork_group WHERE id=p_group AND tenant_id=current_tenant() FOR UPDATE;
 IF NOT FOUND OR NOT steering_authorized(g_.source_run,p_actor,p_operation) OR NOT record_permitted(p_run,p_actor,'')
   OR NOT EXISTS(SELECT FROM fork_line WHERE group_id=p_group AND run_id=p_run)
   OR NOT EXISTS(SELECT FROM person_page_act WHERE id=p_act AND person=p_actor AND passkey=p_key AND expires_at>now()
    AND operation=p_operation AND fields=jsonb_build_object('group',p_group,'destination',p_run,'expected_generation',p_generation))
   THEN RETURN NULL; END IF;
 IF g_.selection_act=p_act AND g_.selected=p_run THEN RETURN jsonb_build_object('state','selected','generation',g_.generation); END IF;
 IF g_.generation<>p_generation THEN RETURN jsonb_build_object('state','stale_generation','code','MCF02');END IF;
 UPDATE fork_group SET selected=p_run,generation=generation+1,selection_act=p_act WHERE id=p_group;
 UPDATE run_head SET hint=true,hint_set_at=now() WHERE run_id=p_run;
 SELECT * INTO r_ FROM run WHERE id=p_run AND tenant_id=g_.tenant_id FOR UPDATE;
 IF r_.status='ended' AND r_.accepted THEN
   SELECT d INTO complete_ FROM run_journal j CROSS JOIN LATERAL jsonb_array_elements(j.body->'decisions') d
     WHERE j.run_id=p_run AND j.kind='decision' AND d->>'kind'='complete' ORDER BY j.position DESC LIMIT 1;
   IF complete_ ? 'reviewed_exports' THEN PERFORM freeze_export_selections(p_run,complete_); END IF;
 END IF;
 RETURN jsonb_build_object('state','selected','generation',p_generation+1,'previous',g_.selected,'selected',p_run,'act',p_act);
END $$;
