-- 12 section 9.7. Reconcile only this caller attempt's sealed child and exported heads.
CREATE FUNCTION mission_control.read_covered_result(p_run_id uuid, p_address text, p_attempt integer) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
  SELECT jsonb_build_object('callee_run_id', r.id, 'status', r.status, 'result', r.result,
      'accepted', r.accepted, 'position', r.position,
      'caller_current', u.attempt=l.attempt AND u.status NOT IN ('cancelled','invalidated'),
      'caller_settlement', a.settlement,
      'terminal_cause', CASE WHEN r.status <> 'ended' THEN NULL
        WHEN r.result='stopped' THEN 'stopped'
        WHEN r.result='failed' THEN 'failed'
        WHEN r.result='completed' AND r.accepted THEN 'accepted'
        WHEN causes.failed THEN 'failed'
        WHEN causes.rejected THEN 'rejected'
        WHEN causes.upstream_cancelled THEN 'cancelled'
        ELSE 'inconsistent' END,
      'required_exports', (SELECT COALESCE(jsonb_agg(e->>'name'),'[]'::jsonb)
        FROM jsonb_array_elements(c.graph::jsonb->'exports') e
        WHERE COALESCE((e->>'required')::boolean,true)),
      'exports',
      CASE WHEN r.status='ended' AND r.accepted AND u.attempt=l.attempt
        AND u.status NOT IN ('cancelled','invalidated') THEN COALESCE((
        SELECT jsonb_object_agg(e->>'name', jsonb_build_object('address', v.address,
            'output', v.output,'attempt',v.attempt,'revision_id',v.revision_id,'revision',v.revision,
            'hash',v.hash,'size',v.size,'media_type',v.media_type,'form',e->>'form'))
          FROM jsonb_array_elements(c.graph::jsonb->'exports') e
          LEFT JOIN LATERAL (
            SELECT h.revision_id FROM mission_control.accepted_head_history h
              WHERE h.run_id=r.id AND h.address=e->>'source' AND h.output=e->>'output'
              ORDER BY h.decision_tx DESC LIMIT 1
          ) h ON NOT e ? 'after'
          LEFT JOIN LATERAL (
            SELECT (d->'reviewed_exports'->(e->>'name')->>'revision_id')::uuid revision_id
            FROM run_journal j CROSS JOIN LATERAL jsonb_array_elements(j.body->'decisions') d
            WHERE j.run_id=r.id AND j.kind='decision' AND j.scope='' AND d->>'kind'='complete'
            ORDER BY j.position DESC LIMIT 1
          ) reviewed ON e ? 'after'
          JOIN mission_control.output_revision v ON v.revision_id=coalesce(reviewed.revision_id,h.revision_id)
        ), '{}'::jsonb) ELSE '{}'::jsonb END)
    FROM mission_control.stage_call l
    JOIN mission_control.run r ON r.id=l.callee_run_id AND r.parent_run_id=l.run_id
    JOIN mission_control.effective_run_configuration c ON c.run_id=r.id
    JOIN mission_control.unit u ON u.run_id=l.run_id AND u.address=l.address
    JOIN mission_control.unit_attempt a ON a.run_id=l.run_id AND a.address=l.address AND a.attempt=l.attempt
    LEFT JOIN LATERAL (
      SELECT bool_or(t.status='failed') AS failed, bool_or(t.status='rejected') AS rejected,
        bool_or(t.status='cancelled' AND t.reason='upstream_not_accepted') AS upstream_cancelled
      FROM mission_control.unit t
      WHERE r.status='ended' AND NOT r.accepted AND t.run_id=r.id AND t.parent='' AND NOT t.held
    ) causes ON true
    WHERE l.run_id=p_run_id AND l.address=p_address AND l.attempt=p_attempt AND u.kind='call'
$$;

