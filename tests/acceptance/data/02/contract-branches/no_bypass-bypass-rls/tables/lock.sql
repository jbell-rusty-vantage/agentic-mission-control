-- A planted package of the contract enforcer (02, 18.4): 03's table `lock`, one tenant table.
CREATE TABLE mission_control.lock (
  tenant_id uuid NOT NULL,
  hash text NOT NULL CHECK (hash ~ '^sha256:[0-9a-f]{64}$'),
  entries jsonb NOT NULL CHECK (jsonb_typeof(entries) = 'object'),
  written_by text NOT NULL CHECK (written_by IN ('draft_check', 'unattended_start')),
  subject_id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, hash)
);
