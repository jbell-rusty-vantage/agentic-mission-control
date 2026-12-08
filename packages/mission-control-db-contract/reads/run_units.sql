-- 05-engine, section 8, Read `run_units.sql`: at most `$4` rows in address order, after `$3`: the columns of `UnitLine`, the attempt's from the unit's current attempt. The reply of `list_units`.
-- parameters: run_id uuid, status text, after text, limit integer
-- reading: "address order" is codepoint order, COLLATE "C" (Python's sorted() of the same strings), for the order
-- and for the page's bound alike, whatever the database's default collation
SELECT u.address,
       u.kind,
       u.status,
       u.held,
       u.attempt,
       CASE
         WHEN u.status = 'running' AND a.settled_at IS NOT NULL AND a.decided_at IS NULL THEN 'awaiting_decision'
         WHEN u.status = 'ready' AND u.wait_reason IS NULL THEN 'awaiting_decision'
         ELSE u.wait_reason
       END AS wait_reason,
       u.wait_detail,
       u.release_result,
       u.reason,
       u.reason_detail,
       a.settlement,
       u.ready_at,
       a.admitted_at,
       a.start_requested_at,
       a.session_started_at,
       a.first_model_call_at,
       a.settled_at,
       a.decided_at,
       u.stage AS definition_address,
       u.parent AS parent_address,
       u.scope AS owner_scope,
       u.product_hash
  FROM mission_control.unit u
  LEFT JOIN mission_control.unit_attempt a
         ON a.run_id = u.run_id AND a.address = u.address AND a.attempt = u.attempt
 WHERE u.run_id = $1::uuid
   AND ($2::text IS NULL OR u.status = $2::text)
   AND ($3::text IS NULL OR u.address COLLATE "C" > $3::text COLLATE "C")
 ORDER BY u.address COLLATE "C"
 LIMIT $4::integer
