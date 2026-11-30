-- 05-engine, section 8, Read `run_sealed_values.sql`: one row, or none: the sealed engine values, the graph's hash, the graph's canonical text and the inputs of 04's `effective_run_configuration` row of the run.
-- parameters: run_id uuid
SELECT scheduler, scope_width, silence_bound_s, reconcile_interval_s, admission_batch, fairness,
       graph_hash, graph, inputs
  FROM mission_control.effective_run_configuration
 WHERE run_id = $1::uuid