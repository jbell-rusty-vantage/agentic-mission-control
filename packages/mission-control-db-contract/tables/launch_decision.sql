-- 04-launch, section 8, Table `launch_decision`: one row for each run that started: what let it through.
CREATE TABLE mission_control.launch_decision (
  id uuid NOT NULL,
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL REFERENCES mission_control.effective_run_configuration (run_id),
  kind text NOT NULL CHECK (kind IN ('person', 'policy', 'standing', 'covered', 'override')),
  -- reading: "equals the run's sealed hash" is decide_launch's; the column holds the pattern
  configuration_hash text NOT NULL CHECK (configuration_hash ~ '^sha256:[0-9a-f]{64}$'),
  approval_id uuid REFERENCES mission_control.approval (id),
  rule_id text,
  policy_version integer,
  -- reading: "an array of what moved": the column holds the array; its elements are 17's
  moved jsonb CHECK (moved IS NULL OR jsonb_typeof(moved) = 'array'),
  parent_run_id uuid,
  -- reading: "a `person`" is the branch's; the column holds the foreign key
  sponsor_id uuid NOT NULL REFERENCES mission_control.principal (id),
  request_id text NOT NULL,
  decided_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id),
  UNIQUE (run_id),
  CHECK (approval_id IS NOT NULL OR kind NOT IN ('person', 'standing', 'covered')),
  CHECK ((rule_id IS NOT NULL) = (kind = 'policy')),
  CHECK ((policy_version IS NOT NULL) = (kind = 'policy')),
  CHECK ((moved IS NOT NULL) = (kind = 'standing')),
  CHECK ((parent_run_id IS NOT NULL) = (kind = 'covered'))
);
