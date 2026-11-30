-- 05-engine, section 8, Read `tick_reply.sql`: the object `apply_decisions` returned for that tick, or no row.
-- parameters: tick_id uuid
SELECT work
  FROM mission_control.tick_record
 WHERE tick_id = $1::uuid