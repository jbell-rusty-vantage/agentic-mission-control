-- 05-engine, section 8, Table `tick_record`: one row for each tick whose `apply_decisions` committed.
CREATE TABLE mission_control.tick_record (
  tenant_id uuid NOT NULL,
  tick_id uuid NOT NULL,
  run_id uuid NOT NULL REFERENCES mission_control.run (id),
  scope text NOT NULL,
  loaded_position bigint NOT NULL,
  woke text[] NOT NULL CHECK (woke <@ ARRAY['start', 'more', 'timer', 'reconcile', 'unit_settled',
                                             'command_accepted', 'lease_released', 'operator_done']::text[]),
  started_at timestamptz NOT NULL,
  lock_wait_ms integer NOT NULL,
  load_ms integer NOT NULL,
  step_ms integer NOT NULL,
  apply_ms integer NOT NULL,
  units_loaded integer NOT NULL,
  decided integer NOT NULL,
  admitted integer NOT NULL,
  starts_listed integer NOT NULL,
  cancels_listed integer NOT NULL,
  head_moved integer NOT NULL CHECK (head_moved BETWEEN 0 AND 2),
  work jsonb NOT NULL,
  PRIMARY KEY (tick_id)
);
CREATE INDEX tick_record_run_scope_started ON mission_control.tick_record (run_id, scope, started_at);
