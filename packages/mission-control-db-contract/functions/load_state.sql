-- 05-engine, section 8, Function `load_state(p_run_id uuid, p_scope text) -> jsonb`: the tick's snapshot of
-- a scope, read by one SELECT statement so that every part is read from one snapshot. Writes nothing.
-- `LANGUAGE sql`, `STABLE`, as 05 says: the tables it reads are created before the functions in schema.sql, so
-- the body resolves when it is created.
-- reading: a unit's "columns" are every column of `unit` but tenant_id and run_id; a missing run or head gives
-- {"run": null}.
-- reading: address order is codepoint order, COLLATE "C" (as Python's sorted()), whatever the database's default
CREATE FUNCTION mission_control.load_state(p_run_id uuid, p_scope text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
    SELECT CASE WHEN r.id IS NULL OR h.run_id IS NULL THEN jsonb_build_object('run', NULL) ELSE jsonb_build_object(
      'run', jsonb_build_object('status', r.status, 'result', r.result, 'position', r.position),
      'head', (SELECT max(position) FROM mission_control.run_head WHERE run_id=p_run_id),
      'units', (
        SELECT COALESCE(jsonb_agg(
                 (to_jsonb(u) - 'tenant_id' - 'run_id') || CASE WHEN u.kind='effect' THEN jsonb_build_object(
                   'expansion',coalesce(u.expansion,'{}')||jsonb_build_object('line_selected',mission_control.selected_effect_line(p_run_id)))
                   ELSE '{}'::jsonb END || jsonb_build_object(
                   'pending', (a.attempt IS NOT NULL AND a.settled_at IS NULL),
                   'holds_slot', (u.kind IN ('agent','call') AND u.status IN ('running', 'paused', 'waiting')
                                  AND a.attempt IS NOT NULL AND a.settled_at IS NULL),
                   'start_listed', (a.start_listed_at IS NOT NULL),
                   'session_started', (a.session_started_at IS NOT NULL),
                   'admitted_at',a.admitted_at,'first_model_call_at',a.first_model_call_at,
                   'last_mark_at', greatest(a.start_listed_at, a.session_started_at, a.alive_at))
                 ORDER BY u.address COLLATE "C"), '[]'::jsonb)
          FROM mission_control.unit u
          LEFT JOIN mission_control.unit_attempt a
                 ON a.run_id = u.run_id AND a.address = u.address AND a.attempt = u.attempt
         WHERE u.run_id = p_run_id),
      'facts', (
        SELECT COALESCE(jsonb_agg(jsonb_build_object('address', f.address, 'name', f.name, 'value', f.value,
                                                     'attempt', f.attempt)
                                  ORDER BY f.address COLLATE "C", f.attempt, f.name), '[]'::jsonb)
          FROM mission_control.fact f WHERE f.run_id = p_run_id),
      'edge_outcomes', (
        SELECT COALESCE(jsonb_agg(jsonb_build_object('upstream', e.upstream, 'consumer', e.consumer,
                                                     'form', e.form, 'outcome', e.outcome)
                                  ORDER BY e.upstream COLLATE "C", e.consumer COLLATE "C", e.form),
                        '[]'::jsonb)
          FROM mission_control.edge_outcome e WHERE e.run_id = p_run_id),
      'accepted_heads', (
        SELECT COALESCE(jsonb_agg(jsonb_build_object('address', ah.address, 'output', ah.output, 'hash', ah.hash,
                                                     'size', ah.size, 'media_type', ah.media_type,
                                                     'attempt', ah.attempt) ||
                                  CASE WHEN selected.revision_id IS NULL THEN '{}'::jsonb ELSE
                                    jsonb_strip_nulls(jsonb_build_object('revision_id',selected.revision_id,
                                        'revision',selected.revision,'assessment',selected.stated->'assessment')) END
                                  ORDER BY ah.address COLLATE "C", ah.attempt, ah.output), '[]'::jsonb)
          FROM mission_control.accepted_head ah LEFT JOIN LATERAL (
            -- A line's own decision wins; a head it has none of was linked from its parent at the fork.
            SELECT x.revision_id,x.revision,x.stated FROM (
              (SELECT r.revision_id,r.revision,r.stated,0 AS rank FROM mission_control.accepted_head_history h
                JOIN mission_control.output_revision r USING (revision_id)
                JOIN mission_control.run_journal j ON j.run_id=h.run_id AND j.tx=h.decision_tx AND (j.kind='decision' OR j.event_type='output.edited')
               WHERE h.run_id=ah.run_id AND h.address=ah.address AND h.output=ah.output
               ORDER BY j.position DESC LIMIT 1)
              UNION ALL
              (SELECT r.revision_id,r.revision,r.stated,1 FROM mission_control.accepted_head_history h
                JOIN mission_control.output_revision r ON r.revision_id=h.revision_id AND r.run_id<>h.run_id
               WHERE h.run_id=ah.run_id AND h.address=ah.address AND h.output=ah.output
               ORDER BY h.decision_tx DESC LIMIT 1)) x
            ORDER BY x.rank LIMIT 1
          ) selected ON TRUE WHERE ah.run_id = p_run_id),
      'settlements', (
        SELECT COALESCE(jsonb_agg(jsonb_build_object('address', a.address, 'attempt', a.attempt,
                                                     'settlement', a.settlement, 'saved_result', a.saved_result,
                                                     'result_hash', a.result_hash)
                                  ORDER BY a.address COLLATE "C", a.attempt), '[]'::jsonb)
          FROM mission_control.unit_attempt a
          JOIN mission_control.unit u ON u.run_id = a.run_id AND u.address = a.address
         WHERE a.run_id = p_run_id AND u.scope = p_scope
           AND a.settled_at IS NOT NULL AND a.decided_at IS NULL),
      'conditions', (
        SELECT COALESCE(jsonb_agg(jsonb_build_object('address', a.address, 'attempt', a.attempt,
                                                     'session', a.conditions->-1->'session',
                                                     'wait_id', a.conditions->-1->'wait_id',
                                                     'condition', a.conditions->-1->'condition',
                                                     'index', jsonb_array_length(a.conditions) - 1)
                                  ORDER BY a.address COLLATE "C", a.attempt), '[]'::jsonb)
          FROM mission_control.unit_attempt a
          JOIN mission_control.unit u ON u.run_id = a.run_id AND u.address = a.address
         WHERE a.run_id = p_run_id AND u.scope = p_scope
           AND a.settled_at IS NULL AND jsonb_array_length(a.conditions) > a.conditions_decided),
      'allocated_slots', (SELECT l.allocated_slots FROM mission_control.stage_call l WHERE l.callee_run_id=r.id),
      'commands', CASE WHEN EXISTS (SELECT 1 FROM mission_control.stage_call l
                                    WHERE l.callee_run_id=r.id AND l.cancel_requested)
                            OR EXISTS (SELECT 1 FROM mission_control.run_journal j WHERE j.run_id=r.id
                                       AND j.event_type='run.stop_requested')
                   THEN '[{"kind":"stop"}]'::jsonb ELSE '[]'::jsonb END ||
         (SELECT coalesce(jsonb_agg(jsonb_build_object('kind','stop','prefix',f.prefix) ORDER BY f.position),'[]'::jsonb)
            FROM mission_control.run_prefix_stop f WHERE f.run_id=r.id) ||
         (SELECT coalesce(jsonb_agg(jsonb_build_object('kind','pause','prefix',f.prefix) ORDER BY f.applied),'[]'::jsonb)
            FROM mission_control.run_control_fence f WHERE f.run_id=r.id AND f.cleared IS NULL) ||
         (SELECT coalesce(jsonb_agg(j.body->'ids'||'{"kind":"limit_extended"}'::jsonb ORDER BY j.position),'[]'::jsonb)
          FROM mission_control.run_journal j WHERE j.run_id=r.id AND j.event_type='container.limit_extended'),
      'timers', '[]'::jsonb) END
      FROM (SELECT 1) AS one
      LEFT JOIN mission_control.run r ON r.id = p_run_id
      LEFT JOIN mission_control.run_head h ON h.run_id = p_run_id AND h.scope = p_scope
$$;
