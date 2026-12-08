-- The exact custody snapshot saved when a native session winds down for a budget decision.
CREATE TABLE mission_control.budget_workspace (
  tenant_id uuid NOT NULL, run_id uuid NOT NULL, address text NOT NULL, attempt integer NOT NULL,
  session integer NOT NULL, wait_id text NOT NULL, snapshot_hash text NOT NULL,
  PRIMARY KEY(run_id,address,attempt,session,wait_id),
  FOREIGN KEY(run_id,address,attempt) REFERENCES mission_control.unit_attempt(run_id,address,attempt)
);
