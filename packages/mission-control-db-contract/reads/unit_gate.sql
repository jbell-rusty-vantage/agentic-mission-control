-- 05-engine, section 8, Read `unit_gate.sql`: one row, or none when the unit or the attempt does not exist: the run's status, the unit's status, whether the attempt is current and whether it settled.
-- parameters: run_id uuid, address text, attempt integer
SELECT CASE WHEN EXISTS(SELECT 1 FROM mission_control.budget_waiter w WHERE w.run_id=r.id AND w.address=u.address
       AND w.attempt=a.attempt AND (w.state='expired' OR (w.state='parked' AND w.expires_at<=statement_timestamp()))) THEN 'ended'
       WHEN EXISTS(SELECT 1 FROM mission_control.run_prefix_stop f WHERE f.run_id=r.id AND (u.address=f.prefix OR starts_with(u.address,f.prefix||'/'))) THEN 'ended'
       WHEN r.status='active' AND (EXISTS(SELECT 1 FROM mission_control.budget_waiter w WHERE w.run_id=r.id AND w.address=u.address
                AND w.attempt=a.attempt AND w.state='parked') OR EXISTS(SELECT 1 FROM mission_control.run_money_account m WHERE m.run_id=r.id
                AND m.maximum_usd <= (SELECT coalesce(sum(p.amount_usd),0) FROM mission_control.money_posting p WHERE p.run_id=r.id)) OR EXISTS(SELECT 1 FROM mission_control.run_control_fence f WHERE f.run_id=r.id AND f.cleared IS NULL
              AND (f.prefix='' OR u.address=f.prefix OR starts_with(u.address,f.prefix||'/')))) THEN 'paused' ELSE r.status END AS run_status,
       u.status AS unit_status,
       (u.attempt = a.attempt) AS current,
       (a.settled_at IS NOT NULL) AS settled,
       EXISTS(SELECT 1 FROM mission_control.sandbox_handoff h WHERE h.run_id=r.id AND h.address=u.address
              AND h.attempt=a.attempt AND h.generation=(a.sessions->-1->>'session')::integer
              AND h.phase NOT IN ('agent_in_control','closed')) AS workspace_held,
       EXISTS(SELECT 1 FROM mission_control.run_money_account m WHERE m.run_id=r.id AND m.maximum_usd<=
        (SELECT coalesce(sum(p.amount_usd),0) FROM mission_control.money_posting p WHERE p.run_id=r.id)) AS budget_exhausted,
       (SELECT w.display->'saved'->>'workspace_hash' FROM mission_control.budget_waiter w WHERE w.run_id=r.id
          AND w.address=u.address AND w.attempt=a.attempt AND w.state='released' ORDER BY w.generation DESC LIMIT 1) AS budget_snapshot
  FROM mission_control.unit u
  JOIN mission_control.run r ON r.id = u.run_id
  JOIN mission_control.unit_attempt a ON a.run_id = u.run_id AND a.address = u.address
 WHERE u.run_id = $1::uuid
   AND u.address = $2::text
   AND a.attempt = $3::integer