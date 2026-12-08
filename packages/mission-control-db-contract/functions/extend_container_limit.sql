-- A person may resume precisely the held map or exhausted loop at the observed run position.
CREATE FUNCTION mission_control.extend_container_limit(p_run_id uuid,p_address text,p_position bigint,p_limit integer,p_actor uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE holder mission_control.unit%ROWTYPE; old_limit integer; pos bigint; current_pos bigint;
        receipt jsonb; origin jsonb;
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('scopes:' || p_run_id,0));
  IF NOT EXISTS (SELECT 1 FROM mission_control.principal WHERE id=p_actor
       AND tenant_id=mission_control.current_tenant() AND kind='person' AND revoked_at IS NULL
       AND (expires_at IS NULL OR expires_at>now())) THEN RETURN NULL; END IF;
  SELECT j.body->'ids'||jsonb_build_object('position',j.position) INTO receipt
    FROM mission_control.run_journal j WHERE j.run_id=p_run_id AND j.event_type='container.limit_extended'
      AND j.body->>'address'=p_address AND (j.body->'ids'->>'observed')::bigint=p_position
      AND (j.body->'ids'->>'limit')::integer=p_limit AND j.body->'ids'->>'person'=p_actor::text;
  IF FOUND THEN RETURN receipt; END IF;
  SELECT position INTO current_pos FROM mission_control.run WHERE id=p_run_id AND status='active' FOR UPDATE;
  IF current_pos IS DISTINCT FROM p_position THEN RETURN NULL; END IF;
  SELECT * INTO holder FROM mission_control.unit WHERE run_id=p_run_id AND address=p_address FOR UPDATE;
  IF NOT FOUND OR NOT holder.held OR holder.status<>'rejected' OR NOT
      ((holder.kind='map' AND holder.wait_detail='MAP_ITEM_LIMIT') OR
       (holder.kind='loop' AND holder.wait_detail='max_iterations')) THEN RETURN NULL; END IF;
  IF holder.kind='loop' THEN
    old_limit:=(holder.expansion->>'max_iterations')::integer;
  ELSE
    SELECT (c.graph::jsonb->'stages'->holder.stage->'kind_fields'->>'max_items')::integer INTO old_limit
      FROM mission_control.effective_run_configuration c WHERE c.run_id=p_run_id;
    SELECT d->'witness'->'source' INTO origin FROM mission_control.run_journal j
      CROSS JOIN LATERAL jsonb_array_elements(j.body->'decisions') d
      WHERE j.run_id=p_run_id AND j.kind='decision' AND d->>'address'=p_address
        AND d->>'wait_detail'='MAP_ITEM_LIMIT' ORDER BY j.position DESC LIMIT 1;
    SELECT greatest(old_limit,max((j.body->'ids'->>'limit')::integer)) INTO old_limit
      FROM mission_control.run_journal j WHERE j.run_id=p_run_id AND j.event_type='container.limit_extended'
      AND j.body->>'address'=p_address;
    IF origin IS NULL THEN RETURN NULL; END IF;
  END IF;
  IF p_limit IS NULL OR old_limit IS NULL OR p_limit<=old_limit THEN RETURN NULL; END IF;
  receipt:=jsonb_build_object('run_id',p_run_id,'address',p_address,'scope',holder.scope,'target',holder.kind,
      'observed',p_position,'previous',old_limit,'limit',p_limit,'person',p_actor,'source',origin);
  UPDATE mission_control.unit SET status='ready',held=false,wait_reason=NULL,wait_detail=NULL,
      release_result='release',updated_at=now(), expansion=CASE WHEN kind='loop'
          THEN expansion||jsonb_build_object('max_iterations',p_limit) ELSE expansion END
    WHERE run_id=p_run_id AND address=p_address;
  PERFORM mission_control.append_event(p_run_id,holder.scope,'container.limit_extended',p_address,holder.attempt,receipt);
  pos:=mission_control.take_positions(p_run_id,1);
  UPDATE mission_control.run_journal SET position=pos WHERE run_id=p_run_id AND tx=txid_current() AND position IS NULL;
  UPDATE mission_control.run_head SET position=pos,hint=true,hint_set_at=now()
    WHERE run_id=p_run_id AND scope=holder.scope;
  RETURN receipt||jsonb_build_object('position',pos);
END
$$;

