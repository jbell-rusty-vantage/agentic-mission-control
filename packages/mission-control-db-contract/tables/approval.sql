-- 04-launch, section 8, Table `approval`: one row for each approval, of two kinds, each with its own states.
CREATE TABLE mission_control.approval (
  id uuid NOT NULL,
  tenant_id uuid NOT NULL,
  kind text NOT NULL CHECK (kind IN ('one_start', 'standing')),
  state text NOT NULL CHECK (
    (kind = 'one_start' AND state IN ('pending', 'approved', 'used', 'lapsed', 'revoked'))
    OR (kind = 'standing' AND state IN ('pending', 'active', 'lapsed', 'revoked'))
  ),
  workflow_id uuid NOT NULL REFERENCES mission_control.workflow (id),
  run_id uuid REFERENCES mission_control.effective_run_configuration (run_id),
  configuration_hash text CHECK (configuration_hash ~ '^sha256:[0-9a-f]{64}$'),
  stable_hash text CHECK (stable_hash ~ '^sha256:[0-9a-f]{64}$'),
  plan_hash text NOT NULL CHECK (plan_hash ~ '^sha256:[0-9a-f]{64}$'),
  renderer_version integer NOT NULL CHECK (renderer_version >= 1),
  short_code text NOT NULL CHECK (short_code ~ '^[0-9A-HJKMNP-TV-Z]{6,12}$'),
  opened_at timestamptz NOT NULL DEFAULT now(),
  opened_by uuid NOT NULL REFERENCES mission_control.principal (id),
  lapses_at timestamptz NOT NULL,
  -- reading: "an object from level (as a string) to a count of at least 1" is checked by type and value; a count
  -- is a whole number
  required jsonb NOT NULL CHECK (
    jsonb_typeof(required) = 'object'
    AND NOT jsonb_path_exists(required, '$.* ? (@.type() != "number" || @ < 1 || @ != @.floor())')
  ),
  -- reading: the array is checked; the keys of each entry are record_approval's
  approvals jsonb NOT NULL CHECK (jsonb_typeof(approvals) = 'array'),
  answer text CHECK (answer IN ('yes', 'no')),
  answered_at timestamptz,
  answered_by uuid REFERENCES mission_control.principal (id),
  used_at timestamptz,
  revoked_at timestamptz,
  revoked_by uuid REFERENCES mission_control.principal (id),
  renews uuid REFERENCES mission_control.approval (id),
  -- reading: `covers` is an object with its five keys, `inputs` an object from name to range; the values of the
  -- other four are 17's
  covers jsonb CHECK (
    covers IS NULL
    OR (jsonb_typeof(covers) = 'object'
        AND covers ?& ARRAY['workflow', 'versions', 'inputs', 'budget', 'expires_at']
        AND jsonb_typeof(covers -> 'inputs') = 'object')
  ),
  request_id text NOT NULL,
  PRIMARY KEY (id),
  CHECK ((run_id IS NOT NULL) = (kind = 'one_start')),
  CHECK ((configuration_hash IS NOT NULL) = (kind = 'one_start')),
  CHECK ((stable_hash IS NOT NULL) = (kind = 'standing')),
  CHECK ((answered_at IS NOT NULL) = (answer IS NOT NULL)),
  CHECK ((answered_by IS NOT NULL) = (answered_at IS NOT NULL)),
  CHECK ((used_at IS NOT NULL) = (state = 'used')),
  CHECK ((revoked_at IS NOT NULL) = (state = 'revoked')),
  CHECK ((revoked_by IS NOT NULL) = (revoked_at IS NOT NULL)),
  CHECK (renews IS NULL OR kind = 'standing'),
  CHECK (covers IS NULL OR kind = 'standing')
);
-- reading: the two unique keys are partial ("where"), so each is a unique index and not a table constraint
CREATE UNIQUE INDEX approval_one_start_run ON mission_control.approval (tenant_id, run_id) WHERE kind = 'one_start';
CREATE UNIQUE INDEX approval_pending_short_code ON mission_control.approval (tenant_id, short_code) WHERE state = 'pending';
CREATE INDEX approval_workflow_answered ON mission_control.approval (tenant_id, workflow_id, answered_by, answered_at DESC) WHERE state IN ('approved', 'used');
