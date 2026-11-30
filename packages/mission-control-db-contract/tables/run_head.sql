-- 05-engine, section 8, Table `run_head`: one row for each scope of a run: its compare-and-set head and its hint flag.
CREATE TABLE mission_control.run_head (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL REFERENCES mission_control.run (id),
  scope text NOT NULL,
  position bigint NOT NULL,
  hint boolean NOT NULL,
  hint_set_at timestamptz,
  hint_cleared_at timestamptz,
  ticked_at timestamptz,
  PRIMARY KEY (run_id, scope)
);
