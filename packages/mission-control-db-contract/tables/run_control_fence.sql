-- One open pause per prefix; overlapping scopes remain independently fenced.
CREATE TABLE mission_control.run_control_fence (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL REFERENCES mission_control.run(id),
  prefix text NOT NULL,
  pause_ref text NOT NULL,
  applied bigint NOT NULL,
  cleared bigint,
  PRIMARY KEY (run_id,pause_ref)
);
CREATE UNIQUE INDEX run_control_open_prefix ON mission_control.run_control_fence(run_id,prefix) WHERE cleared IS NULL;
