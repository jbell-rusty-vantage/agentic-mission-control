-- 05-engine, section 8, Read `run_journal_rows.sql`: every row of the run's journal in position order. Read by the test of A8.
-- parameters: run_id uuid
SELECT position, kind, scope, body
  FROM mission_control.run_journal
 WHERE run_id = $1::uuid
 ORDER BY position