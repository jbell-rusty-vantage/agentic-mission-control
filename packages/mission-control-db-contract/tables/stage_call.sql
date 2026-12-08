-- One allocation, authority chain and input projection per admitted call attempt.
CREATE TABLE mission_control.stage_call (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL,
  address text NOT NULL,
  attempt integer NOT NULL,
  callee_run_id uuid NOT NULL UNIQUE REFERENCES mission_control.run (id),
  parent_decision_id uuid NOT NULL REFERENCES mission_control.launch_decision (id),
  workflow_ref text NOT NULL,
  workflow_hash text NOT NULL,
  inputs jsonb NOT NULL CHECK (jsonb_typeof(inputs) = 'array'),
  allocated_slots integer NOT NULL CHECK (allocated_slots > 0),
  cancel_requested boolean NOT NULL DEFAULT false,
  released_at timestamptz,
  PRIMARY KEY (run_id, address, attempt),
  FOREIGN KEY (run_id,address,attempt) REFERENCES mission_control.unit_attempt (run_id,address,attempt)
);
