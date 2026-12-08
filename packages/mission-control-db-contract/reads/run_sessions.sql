-- 07-record, section 8, Read `run_sessions.sql`: the distinct `address text` of the run's entries, in address order.
-- parameters: run_id uuid
-- reading: address order is codepoint order, COLLATE "C" (05's address order); GROUP BY gives the distinct
-- addresses, since SELECT DISTINCT cannot order by a collated expression it does not select
SELECT e.address
FROM mission_control.entry AS e
WHERE e.run_id = $1::uuid AND e.kind <> 'reasoning' AND e.data_class IS NULL AND e.terms IS NULL
GROUP BY e.address
ORDER BY e.address COLLATE "C"
