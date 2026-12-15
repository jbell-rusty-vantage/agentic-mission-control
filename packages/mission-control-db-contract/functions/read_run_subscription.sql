-- People require record permission. The submitting agent has a separate status-only audience.
CREATE FUNCTION mission_control.read_run_subscription(p_run uuid,p_reader uuid,p_prefix text,p_view jsonb,p_cursor uuid,p_through uuid,p_history boolean,p_limit integer)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE
  audience_ bytea;
  salt_ uuid;
  start_ uuid;
  next_ uuid;
  end_ uuid;
  after_ bigint:=0;
  previous_ bigint:=0;
  bound_ bigint;
  h_ bigint;
  high_ bigint;
  last_ bigint;
  current_ bigint;
  snapshot_ boolean:=p_cursor IS NULL AND NOT p_history;
  items_ jsonb;
  more_ boolean;
  money_ boolean;
  submitter_ boolean:=coalesce(p_view->>'policy'='submitter-status/1',false);
BEGIN
  IF p_limit NOT BETWEEN 1 AND 100 OR p_limit IS NULL OR p_prefix IS NULL OR p_view IS NULL
     OR jsonb_typeof(p_view->'kinds') IS DISTINCT FROM 'array' THEN RETURN NULL; END IF;
  IF NOT submitter_ AND NOT record_permitted(p_run,p_reader,p_prefix) THEN RETURN NULL; END IF;
  audience_:=subscription_audience(p_run,p_reader,p_prefix,p_view);
  IF audience_ IS NULL THEN RETURN NULL; END IF;
  IF p_cursor IS NOT NULL THEN
    SELECT position,visible INTO after_,previous_ FROM subscription_mark WHERE id=p_cursor
      AND tenant_id=current_tenant() AND run_id=p_run AND reader=p_reader AND audience=audience_
      AND expires_at>clock_timestamp();
    IF NOT FOUND THEN RETURN jsonb_build_object('state','gap'); END IF;
  END IF;
  IF p_through IS NOT NULL THEN
    SELECT position INTO bound_ FROM subscription_mark WHERE id=p_through
      AND tenant_id=current_tenant() AND run_id=p_run AND reader=p_reader AND audience=audience_
      AND expires_at>clock_timestamp() AND position>=after_;
    IF NOT FOUND OR snapshot_ THEN RETURN jsonb_build_object('state','gap'); END IF;
  END IF;
  start_:=subscription_cursor(p_run,p_reader,audience_,0,0);
  SELECT salt INTO salt_ FROM subscription_mark WHERE id=start_ AND tenant_id=current_tenant();
  IF salt_ IS NULL THEN RETURN jsonb_build_object('state','gap'); END IF;
  money_:=NOT submitter_ AND budget_authorized(p_run,p_reader,p_view->>'budget_operation');

  -- H, open states and the suffix share a statement snapshot. Neither the private
  -- journal position nor the per-session entry ordinal belongs to this projection.
  WITH candidates AS (
    SELECT c.position,c.address,
      CASE WHEN c.descriptor->>'state'='open' THEN 'entry.opened' ELSE 'entry.closed' END AS kind,
      e.state='open' AND c.descriptor->>'state'='open'
        AND e.reopened=(c.descriptor->>'reopened')::integer AS present,
      c.descriptor->'at' AS at_,
      jsonb_strip_nulls(jsonb_build_object('entry',c.entry_id,'type',c.descriptor->'kind',
        'state',c.descriptor->'state','attempt',c.descriptor->'attempt','session',c.descriptor->'session',
        'reopened',c.descriptor->'reopened','generation',c.descriptor->'generation',
        'filled_in',c.opened_filled,'abandoned',c.descriptor->'abandoned_reason',
        'output',CASE WHEN c.descriptor->>'state'='closed' AND c.descriptor->>'kind'='output_submitted' THEN
          (SELECT jsonb_build_object('name',o.output,'revision',o.revision,'id',o.revision_id)
           FROM output_revision o WHERE o.run_id=p_run AND o.tenant_id=c.tenant_id
             AND o.revision_id=c.entry_id AND o.output ~ '^[a-z][a-z0-9_]{0,127}$') END,
        'usage',CASE WHEN money_ AND c.descriptor->>'state'='closed' THEN
          (SELECT jsonb_build_object('quantity',sum(m.quantity)::text,'usd',sum(m.amount_usd)::text)
           FROM money_posting m WHERE m.run_id=p_run AND m.tenant_id=c.tenant_id AND m.position=c.position
           HAVING count(*)>0) END)) AS payload
    FROM record_change c JOIN entry e ON e.id=c.entry_id AND e.run_id=c.run_id AND e.tenant_id=c.tenant_id
    WHERE NOT submitter_ AND c.tenant_id=current_tenant() AND c.run_id=p_run AND c.position>after_
      AND (bound_ IS NULL OR c.position<=bound_)
      AND e.kind<>'reasoning' AND e.data_class IS NULL AND e.terms IS NULL
      AND c.descriptor->>'kind'<>'reasoning' AND NOT c.descriptor ?| ARRAY['class','terms']
    UNION ALL
    SELECT j.position,j.body->>'address',j.event_type,j.event_type='stage.admitted',
      to_jsonb(to_char(j.at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"')),
      CASE WHEN submitter_ THEN jsonb_build_object('attempt',j.body->'attempt') ELSE
      jsonb_strip_nulls(jsonb_build_object('attempt',j.body->'attempt',
        'command',CASE WHEN j.event_type IN ('command.accepted','command.refused','command.applied') AND
           j.body#>>'{ids,kind}' IN ('pause','resume','stop','tell','interrupt','relay','add_context','raise_budget')
           THEN j.body#>>'{ids,kind}' END,
        'generation',CASE WHEN jsonb_typeof(j.body#>'{ids,generation}')='number' THEN j.body#>'{ids,generation}' END,
        'exchange',CASE WHEN jsonb_typeof(j.body#>'{ids,exchange}')='number' THEN j.body#>'{ids,exchange}' END,
        'revision',CASE WHEN j.event_type='output.edited' THEN j.body#>'{ids,revision_id}' END,
        'parent',CASE WHEN j.event_type='output.edited' THEN j.body#>'{ids,parent}' END)) END
    FROM run_journal j
    WHERE j.tenant_id=current_tenant() AND j.run_id=p_run AND j.position>after_
      AND (NOT submitter_ OR split_part(j.event_type,'.',1) IN
           ('launch','run','stage','request','review','budget','takeover','approval'))
      AND (bound_ IS NULL OR j.position<=bound_) AND j.event_type IN (
        -- BEGIN GENERATED JOURNAL KINDS
        'agent.retry_requested',
        'approval.revoked',
        'budget.readmitted',
        'budget.released',
        'budget.waiting',
        'command.accepted',
        'command.applied',
        'command.claimed',
        'command.refused',
        'container.limit_extended',
        'effect.confirmed',
        'effect.prepared',
        'effect.probe_requested',
        'launch.decided',
        'launch.waiting',
        'output.edited',
        'request.answered',
        'request.opened',
        'review.resolved',
        'run.ended',
        'run.started',
        'run.stop_requested',
        'stage.accepted',
        'stage.admitted',
        'stage.cancelled',
        'stage.failed',
        'stage.invalidated',
        'stage.paused',
        'stage.ready',
        'stage.rejected',
        'stage.resumed',
        'stage.skipped',
        'stage.waiting',
        'subagent.ask_back',
        'subagent.begin',
        'subagent.closed',
        'subagent.exchange_replied',
        'subagent.native_spawn',
        'subagent.relayed',
        'subagent.report',
        'subagent.send',
        'subagent.spawn',
        'takeover.held',
        'takeover.returned',
        'takeover.revoking_agent'
        -- END GENERATED JOURNAL KINDS
      )
  ), visible AS MATERIALIZED (
    SELECT *,previous_+row_number() OVER (ORDER BY position) AS seq FROM candidates
    WHERE p_view->'kinds' ? kind
      AND (p_prefix='' OR address=p_prefix OR starts_with(address,p_prefix||'/'))
      AND cardinality(string_to_array(address,'/'))-cardinality(string_to_array(p_prefix,'/'))
          <=(p_view->>'depth')::integer
  ), selected AS (
    SELECT * FROM visible WHERE NOT snapshot_ OR present ORDER BY position LIMIT p_limit+1
  ), page AS (SELECT * FROM selected ORDER BY position LIMIT p_limit)
  SELECT coalesce((SELECT max(position) FROM visible),after_),
         coalesce((SELECT max(seq) FROM visible),previous_),
         coalesce(max(position),after_),coalesce(max(seq),previous_),
         (SELECT count(*)>p_limit FROM selected),
         coalesce(jsonb_agg(jsonb_build_object('seq',seq,'kind',kind,'at',at_,
           'id',encode(sha256(convert_to(salt_::text||'/'||position::text,'UTF8')),'hex'),
           'payload',payload||jsonb_build_object('address',address))
           ORDER BY position),'[]'::jsonb)
    INTO h_,high_,last_,current_,more_,items_ FROM page;

  IF (NOT submitter_ AND NOT record_permitted(p_run,p_reader,p_prefix))
     OR subscription_audience(p_run,p_reader,p_prefix,p_view) IS DISTINCT FROM audience_ THEN RETURN NULL; END IF;
  IF snapshot_ THEN last_:=h_; current_:=high_; END IF;
  next_:=subscription_cursor(p_run,p_reader,audience_,current_,last_);
  end_:=subscription_cursor(p_run,p_reader,audience_,high_,h_);
  IF next_ IS NULL OR end_ IS NULL THEN RETURN jsonb_build_object('state','gap'); END IF;
  IF snapshot_ AND more_ THEN
    RETURN jsonb_build_object('state','narrow_prefix','history_cursor',start_,'cut_cursor',end_);
  END IF;
  RETURN jsonb_build_object('state',CASE WHEN snapshot_ THEN 'snapshot' ELSE 'changes' END,
    'scope',encode(sha256(uuid_send(salt_)),'hex'),'cursor',next_,'history_cursor',start_,
    'cut_cursor',end_,'from',previous_,'to',current_,'high_water',high_,'more',more_,'items',items_);
END $$;
