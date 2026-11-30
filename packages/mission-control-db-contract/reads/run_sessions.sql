-- 07-record, section 8, Read `run_sessions.sql`: the distinct `address text` of the run's entries, in address order.
-- parameters: run_id uuid
SELECT DISTINCT e.address
FROM mission_control.entry AS e
WHERE e.run_id = $1::uuid
ORDER BY e.address
