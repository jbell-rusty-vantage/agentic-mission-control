-- A permanent fence on a subtree, visible to the scheduler and the unit gate.
CREATE TABLE mission_control.run_prefix_stop (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL REFERENCES mission_control.run(id),
  prefix text NOT NULL CHECK (prefix<>''),
  position bigint NOT NULL,
  PRIMARY KEY(run_id,prefix)
);
