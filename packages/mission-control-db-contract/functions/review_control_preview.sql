-- A displayed control freezes the concrete reachable units in this scope and the generation it closes.
CREATE FUNCTION mission_control.review_control_preview(p_run uuid,p_task text,p_round integer,p_actor uuid,p_action text,p_stage text)
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE holder_ unit%ROWTYPE; display_ jsonb; frontier_ jsonb; binding_ jsonb;
BEGIN
 IF p_action NOT IN ('go_back','stop') THEN RETURN NULL; END IF;
 display_:=review_packet_for(p_run,p_task,p_round,p_actor);
 IF display_ IS NULL THEN RETURN NULL; END IF;
 SELECT * INTO holder_ FROM unit WHERE run_id=p_run AND address=p_task;
 IF holder_.status<>'waiting' OR coalesce((holder_.expansion->>'review_round')::integer,1)<>p_round OR holder_.wait_detail<>'checkpoint_review' THEN RETURN NULL; END IF;
 IF p_action='go_back' AND NOT EXISTS(SELECT FROM jsonb_array_elements(display_#>'{packet,entries}') v WHERE v->>'address'=p_stage) THEN RETURN NULL;END IF;
 -- A local rewind requires an exact mapping of graph definitions to the requested concrete scope.
 WITH RECURSIVE targets(address,stage) AS(
   SELECT u.address,u.stage FROM unit u WHERE u.run_id=p_run AND u.scope=holder_.scope AND (p_action='stop' OR u.address=p_stage)
   UNION
   SELECT u.address,u.stage FROM targets t JOIN unit u ON u.run_id=p_run AND u.scope=holder_.scope
    AND u.parent=(SELECT parent FROM unit x WHERE x.run_id=p_run AND x.address=t.address)
    JOIN effective_run_configuration c ON c.run_id=p_run WHERE EXISTS
     (SELECT FROM jsonb_array_elements(c.graph::jsonb->'stages'->u.stage->'incoming') edge WHERE edge->>'source'=t.stage)
 )
 SELECT jsonb_agg(jsonb_build_object('address',u.address,'attempt',u.attempt,'status',u.status,'kind',u.kind)
    ORDER BY u.address) INTO frontier_ FROM targets t JOIN unit u ON u.run_id=p_run AND u.address=t.address;
 IF frontier_ IS NULL OR (p_action='go_back' AND (NOT frontier_ @> jsonb_build_array(jsonb_build_object('address',p_task))
    OR EXISTS(SELECT FROM jsonb_array_elements(frontier_) v WHERE v->>'status' IN ('running','paused') OR
      (v->>'kind' IN ('effect','call','map','loop','subgraph') AND v->>'status'<>'blocked')))) THEN RETURN NULL; END IF;
 binding_:=jsonb_build_object('scope',holder_.scope,'line',p_run,'cycle',coalesce((holder_.expansion->>'cycle')::integer,1),
     'generation',p_round)||CASE WHEN p_action='go_back' THEN jsonb_build_object('stage',p_stage) ELSE '{}'::jsonb END;
 RETURN jsonb_build_object('frontier',frontier_,'payload',binding_||jsonb_build_object('frontier_hash',
     'sha256:'||encode(sha256(convert_to(jsonb_build_array(display_->>'packet_hash',binding_,frontier_)::text,'UTF8')),'hex')));
END $$;
