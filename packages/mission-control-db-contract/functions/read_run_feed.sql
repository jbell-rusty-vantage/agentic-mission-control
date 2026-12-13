-- Capture a consistent snapshot or ordered suffix, then persist its scoped resume mark.
CREATE FUNCTION mission_control.read_run_feed(p_run_id uuid,p_reader uuid,p_prefix text,p_mark uuid,p_limit integer)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE
  h bigint;
  previous bigint;
  resume_at bigint;
  mark uuid;
  beginning uuid;
  items jsonb;
  extra boolean;
BEGIN
  IF NOT record_permitted(p_run_id,p_reader,p_prefix) OR p_limit NOT BETWEEN 1 AND 100 THEN
    RETURN NULL;
  END IF;
  IF p_mark IS NOT NULL THEN
    SELECT position INTO previous FROM record_resume WHERE id=p_mark AND reader=p_reader
      AND run_id=p_run_id AND prefix=p_prefix AND tenant_id=current_tenant();
    IF NOT FOUND THEN RETURN jsonb_build_object('state','unknown_cursor'); END IF;
  ELSE
    -- The same scope can also replay from the start. This is one reusable mark, not
    -- another transcript. It remains available when a snapshot exceeds the page.
    SELECT id INTO beginning FROM record_resume
      WHERE run_id=p_run_id AND reader=p_reader AND prefix=p_prefix AND position=0 AND tenant_id=current_tenant();
    IF NOT FOUND THEN
      INSERT INTO record_resume(tenant_id,run_id,reader,prefix,position)
        VALUES(current_tenant(),p_run_id,p_reader,p_prefix,0)
        ON CONFLICT(run_id,reader,prefix,position) DO UPDATE SET position=EXCLUDED.position
        RETURNING id INTO beginning;
    END IF;
  END IF;
  -- H, the open entries and the suffix all come from one statement snapshot.
  WITH high AS (SELECT r.position FROM run r WHERE r.id=p_run_id AND r.tenant_id=current_tenant()),
  visible AS (
    SELECT e.position,record_descriptor(e.id) || jsonb_build_object('type','entry.opened') AS item
    FROM entry e WHERE previous IS NULL AND e.run_id=p_run_id AND e.state='open'
      AND e.kind<>'reasoning' AND e.data_class IS NULL AND e.terms IS NULL
      AND (p_prefix='' OR e.address=p_prefix OR starts_with(e.address,p_prefix||'/'))
    UNION ALL
    SELECT c.position,c.descriptor || jsonb_build_object('type',CASE WHEN c.descriptor->>'state'='open'
      THEN 'entry.opened' ELSE 'entry.closed' END) FROM record_change c
      WHERE previous IS NOT NULL AND c.run_id=p_run_id AND c.position>previous
      AND c.descriptor->>'kind'<>'reasoning' AND NOT c.descriptor ?| ARRAY['class','terms']
      AND (p_prefix='' OR c.address=p_prefix OR starts_with(c.address,p_prefix||'/'))
    UNION ALL
    -- Keep first snapshots small. Suffixes include public lifecycle transitions,
    -- never decision bodies, messages, actor names, credentials or command payloads.
    SELECT j.position,jsonb_build_object('type','event','kind',j.event_type,'address',j.body->>'address',
      'attempt',j.body->'attempt','plan_hash',j.body#>'{ids,plan_hash}') ||
      CASE WHEN previous IS NULL THEN '{}'::jsonb ELSE
        jsonb_strip_nulls(jsonb_build_object('at',j.at,
          'command',CASE WHEN j.event_type IN ('command.accepted','command.refused') AND
             j.body#>>'{ids,kind}' IN ('pause','resume','stop','tell','interrupt','relay','add_context','raise_budget')
             THEN j.body#>>'{ids,kind}' END,
          'generation',CASE WHEN jsonb_typeof(j.body#>'{ids,generation}')='number' THEN j.body#>'{ids,generation}' END,
          'exchange',CASE WHEN jsonb_typeof(j.body#>'{ids,exchange}')='number' THEN j.body#>'{ids,exchange}' END))
      END FROM run_journal j
      WHERE j.run_id=p_run_id AND j.position IS NOT NULL
      AND ((previous IS NULL AND j.event_type='stage.admitted') OR
           (previous IS NOT NULL AND j.position>previous AND j.event_type IN (
             'launch.waiting','launch.decided','run.started','run.ended','run.stop_requested',
             'stage.ready','stage.admitted','stage.waiting','stage.paused','stage.resumed','stage.skipped',
             'stage.accepted','stage.rejected','stage.failed','stage.cancelled','stage.invalidated',
             'command.accepted','command.claimed','command.applied','command.refused',
             'request.opened','request.answered','subagent.spawn','subagent.native_spawn',
             'subagent.begin','subagent.exchange_replied','subagent.ask_back','subagent.send',
             'subagent.report','subagent.closed','subagent.relayed')))
      AND (p_prefix='' OR j.body->>'address'=p_prefix OR starts_with(j.body->>'address',p_prefix||'/'))
  ), page AS (SELECT position,item FROM visible ORDER BY position LIMIT p_limit+1),
  kept AS (SELECT * FROM page ORDER BY position LIMIT p_limit)
  SELECT high.position,coalesce((SELECT jsonb_agg(item || jsonb_build_object('position',position)
    ORDER BY position) FROM kept),'[]'::jsonb),(SELECT count(*)>p_limit FROM page),
    (SELECT max(position) FROM kept) INTO h,items,extra,resume_at FROM high;
  IF previous IS NULL AND extra THEN
    RETURN jsonb_build_object('state','narrow_prefix','history_cursor',beginning,
      'run_id',p_run_id,'prefix',p_prefix);
  END IF;
  IF NOT extra THEN resume_at:=h; END IF;
  -- Do not rewrite a row on every idle poll or repeated export.
  SELECT id INTO mark FROM record_resume
    WHERE run_id=p_run_id AND reader=p_reader AND prefix=p_prefix AND position=resume_at AND tenant_id=current_tenant();
  IF NOT FOUND THEN
    INSERT INTO record_resume(tenant_id,run_id,reader,prefix,position)
      VALUES(current_tenant(),p_run_id,p_reader,p_prefix,resume_at)
      ON CONFLICT(run_id,reader,prefix,position) DO UPDATE SET position=EXCLUDED.position
      RETURNING id INTO mark;
  END IF;
  RETURN jsonb_build_object('state',CASE WHEN previous IS NULL THEN 'snapshot' ELSE 'changes' END,
    'cursor',mark,'items',items,'more',extra,'run_id',p_run_id,'line',p_run_id,'prefix',p_prefix,
    'high_water',CASE WHEN p_prefix='' THEN h END) ||
    CASE WHEN previous IS NULL THEN jsonb_build_object('history_cursor',beginning) ELSE '{}'::jsonb END;
END $$;
