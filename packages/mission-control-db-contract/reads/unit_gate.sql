-- 05-engine, section 8, Read `unit_gate.sql`: one row, or none when the unit or the attempt does not exist: the run's status, the unit's status, whether the attempt is current and whether it settled.
-- parameters: run_id uuid, address text, attempt integer
SELECT r.status AS run_status,
       u.status AS unit_status,
       (u.attempt = a.attempt) AS current,
       (a.settled_at IS NOT NULL) AS settled
  FROM mission_control.unit u
  JOIN mission_control.run r ON r.id = u.run_id
  JOIN mission_control.unit_attempt a ON a.run_id = u.run_id AND a.address = u.address
 WHERE u.run_id = $1::uuid
   AND u.address = $2::text
   AND a.attempt = $3::integer