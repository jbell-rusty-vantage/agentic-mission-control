-- 05-engine, section 8, Read `unit_plan.sql`: one row, or none: the attempt's sealed plan, its hash, its configuration hash and its repair turns.
-- parameters: run_id uuid, address text, attempt integer
SELECT plan, plan_hash, configuration_hash, repair_turns
  FROM mission_control.unit_attempt
 WHERE run_id = $1::uuid
   AND address = $2::text
   AND attempt = $3::integer