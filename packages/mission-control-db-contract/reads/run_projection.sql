-- 05-engine, section 8, Read `run_projection.sql`: one row: the run's units (the twelve columns of `UnitProjection`), edge outcomes, facts, accepted heads, result and accepted. Read by the test of A8.
-- parameters: run_id uuid
-- reading: one row always; with no run row, every list is empty and result and accepted are null.
-- reading: addresses are ordered in codepoint order, COLLATE "C" (05's address order, as Python's sorted())
SELECT (SELECT COALESCE(jsonb_agg(jsonb_build_object(
                 'address', u.address, 'stage', u.stage, 'kind', u.kind, 'parent', u.parent,
                 'status', u.status, 'held', u.held, 'attempt', u.attempt, 'wait_reason', u.wait_reason,
                 'wait_detail', u.wait_detail, 'release_result', u.release_result, 'reason', u.reason,
                 'reason_detail', u.reason_detail) ORDER BY u.address COLLATE "C"), '[]'::jsonb)
          FROM mission_control.unit u WHERE u.run_id = $1::uuid) AS units,
       (SELECT COALESCE(jsonb_agg(jsonb_build_object(
                 'upstream', e.upstream, 'consumer', e.consumer, 'form', e.form, 'outcome', e.outcome)
                 ORDER BY e.upstream COLLATE "C", e.consumer COLLATE "C", e.form), '[]'::jsonb)
          FROM mission_control.edge_outcome e WHERE e.run_id = $1::uuid) AS edge_outcomes,
       (SELECT COALESCE(jsonb_agg(jsonb_build_object('address', f.address, 'name', f.name, 'value', f.value)
                 ORDER BY f.address COLLATE "C", f.name), '[]'::jsonb)
          FROM mission_control.fact f WHERE f.run_id = $1::uuid) AS facts,
       (SELECT COALESCE(jsonb_agg(jsonb_build_object('address', h.address, 'output', h.output, 'hash', h.hash)
                 ORDER BY h.address COLLATE "C", h.output), '[]'::jsonb)
          FROM mission_control.accepted_head h WHERE h.run_id = $1::uuid) AS accepted_heads,
       r.result,
       r.accepted
  FROM (SELECT 1) AS one
  LEFT JOIN mission_control.run r ON r.id = $1::uuid