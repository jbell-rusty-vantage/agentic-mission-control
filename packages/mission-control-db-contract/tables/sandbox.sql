-- 10-sandbox-and-environment, section 8, Table `sandbox`: one row for each sandbox Mission Control asked a sandbox provider for (R-10-7, R-10-12, R-10-66). No row is ever deleted.
CREATE TABLE mission_control.sandbox (
  tenant_id uuid NOT NULL,
  id text NOT NULL CHECK (id ~ '^mc-[0-9a-f]{32}$'),
  provider text NOT NULL CHECK (provider ~ '^[a-z][a-z0-9_]{0,31}$'),
  run_id uuid NOT NULL,
  unit_address text NOT NULL,
  attempt integer NOT NULL CHECK (attempt >= 1),
  recipe_hash text NOT NULL CHECK (recipe_hash ~ '^sha256:[0-9a-f]{64}$'),
  size text NOT NULL CHECK (size IN ('small', 'medium', 'large')),
  network text NOT NULL CHECK (network IN ('locked', 'networked')),
  hosts text[] NOT NULL CHECK (cardinality(hosts) <= 64),
  -- reading: "an array of at most 16 objects with the four keys" is held by claim_sandbox; the column holds the array
  grants jsonb NOT NULL CHECK (jsonb_typeof(grants) = 'array' AND jsonb_array_length(grants) <= 16),
  state text NOT NULL CHECK (state IN ('starting', 'running', 'stopped', 'released', 'failed')),
  exit_address inet CHECK (exit_address IS NULL OR state = 'running'),
  address_at timestamptz,
  created_at timestamptz NOT NULL,
  started_at timestamptz,
  released_at timestamptz,
  CONSTRAINT sandbox_pkey PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (run_id, unit_address, attempt) REFERENCES mission_control.unit_attempt (run_id, address, attempt),
  CHECK (network = 'networked' OR cardinality(hosts) = 0),
  CHECK ((exit_address IS NULL) = (address_at IS NULL)),
  CHECK ((state IN ('released', 'failed')) = (released_at IS NOT NULL))
);
CREATE UNIQUE INDEX sandbox_attempt_key ON mission_control.sandbox (tenant_id, run_id, unit_address, attempt);
CREATE INDEX sandbox_exit_address_idx ON mission_control.sandbox (exit_address, address_at DESC) WHERE exit_address IS NOT NULL;
CREATE INDEX sandbox_live_idx ON mission_control.sandbox (tenant_id, state) WHERE state NOT IN ('released', 'failed');
