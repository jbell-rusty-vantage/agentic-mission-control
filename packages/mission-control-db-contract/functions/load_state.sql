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
      'head', h.position,
      'units', (
        SELECT COALESCE(jsonb_agg(
                 (to_jsonb(u) - 'tenant_id' - 'run_id') || jsonb_build_object(
                   'pending', (a.attempt IS NOT NULL AND a.settled_at IS NULL),
                   'holds_slot', (u.kind = 'agent' AND u.status IN ('running', 'paused', 'waiting')
                                  AND a.attempt IS NOT NULL AND a.settled_at IS NULL),
                   'start_listed', (a.start_listed_at IS NOT NULL),
                   'session_started', (a.session_started_at IS NOT NULL),
                   'last_mark_at', greatest(a.start_listed_at, a.session_started_at, a.alive_at))
                 ORDER BY u.address COLLATE "C"), '[]'::jsonb)
          FROM mission_control.unit u
          LEFT JOIN mission_control.unit_attempt a
                 ON a.run_id = u.run_id AND a.address = u.address AND a.attempt = u.attempt
         WHERE u.run_id = p_run_id AND u.scope = p_scope),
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
                                                     'attempt', ah.attempt)
                                  ORDER BY ah.address COLLATE "C", ah.attempt, ah.output), '[]'::jsonb)
          FROM mission_control.accepted_head ah WHERE ah.run_id = p_run_id),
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
      'commands', '[]'::jsonb,
      'timers', '[]'::jsonb) END
      FROM (SELECT 1) AS one
      LEFT JOIN mission_control.run r ON r.id = p_run_id
      LEFT JOIN mission_control.run_head h ON h.run_id = p_run_id AND h.scope = p_scope
$$;
