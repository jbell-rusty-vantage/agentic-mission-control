-- 07-record, section 8, Table `entry_batch`: one row for each batch `append_entries` applied: the reply it returned, under the run, the session log and the batch id (R-07-19, R-07-70).
CREATE TABLE mission_control.entry_batch (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL REFERENCES mission_control.run (id),
  address text NOT NULL,
  batch_id uuid NOT NULL,
  batch_hash text NOT NULL CHECK (batch_hash ~ '^sha256:[0-9a-f]{64}$'),
  reply jsonb NOT NULL,
  created_at timestamptz NOT NULL,
  PRIMARY KEY (run_id, address, batch_id)
);
