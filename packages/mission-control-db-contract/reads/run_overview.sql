-- 05-engine, section 8, Read `run_overview.sql`: one row, or none: the run, its units by status, its open units by wait reason and its ticks. The reply of `show_run`.
-- parameters: run_id uuid
-- reading: `waiting` counts the open units that are not running whose wait reason, with `awaiting_decision`
-- derived (a `ready` unit with no stored wait reason, 7.11), is not null; a `running` unit never counts.
SELECT r.id AS run_id,
       r.workflow_id,
       r.status,
       r.result,
       r.accepted,
       r.created_at,
       r.started_at,
       r.ended_at,
       r.position,
       (SELECT jsonb_object_agg(s.status, (SELECT count(*) FROM mission_control.unit u
                                            WHERE u.run_id = r.id AND u.status = s.status))
          FROM unnest(ARRAY['blocked', 'ready', 'running', 'paused', 'waiting', 'accepted', 'rejected', 'failed',
                            'cancelled', 'skipped', 'invalidated']) AS s(status)) AS units,
       (SELECT COALESCE(jsonb_object_agg(w.wait_reason, w.n), '{}'::jsonb)
          FROM (SELECT d.wait_reason, count(*) AS n
                  FROM (SELECT CASE
                                 WHEN u.status = 'ready' AND u.wait_reason IS NULL THEN 'awaiting_decision'
                                 ELSE u.wait_reason
                               END AS wait_reason
                          FROM mission_control.unit u
                         WHERE u.run_id = r.id
                           AND u.status <> 'running'
                           AND NOT (u.status IN ('accepted', 'skipped', 'cancelled', 'invalidated')
                                    OR (u.status IN ('rejected', 'failed') AND NOT u.held))) AS d
                 WHERE d.wait_reason IS NOT NULL
                 GROUP BY d.wait_reason) AS w) AS waiting,
       (SELECT max(t.started_at) FROM mission_control.tick_record t WHERE t.run_id = r.id) AS last_tick_at,
       (SELECT count(*) FROM mission_control.tick_record t WHERE t.run_id = r.id) AS ticks
  FROM mission_control.run r
 WHERE r.id = $1::uuid