-- 03-manifest-and-compiler, section 8, Table `check_result`: one row for each draft check: the check's result.
CREATE TABLE mission_control.check_result (
  id uuid NOT NULL,
  tenant_id uuid NOT NULL,
  workflow_id uuid NOT NULL,
  manifest_hash text NOT NULL CHECK (manifest_hash ~ '^sha256:[0-9a-f]{64}$'),
  result_hash text NOT NULL CHECK (result_hash ~ '^sha256:[0-9a-f]{64}$'),
  release text NOT NULL CHECK (release <> ''),
  catalog_generation text NOT NULL CHECK (catalog_generation <> ''),
  provider_table_version text NOT NULL CHECK (provider_table_version <> ''),
  outcome text NOT NULL CHECK (outcome IN ('passed', 'refused', 'open')),
  refusals jsonb NOT NULL,
  open_items jsonb NOT NULL,
  warnings jsonb NOT NULL,
  forecast_hash text CHECK (forecast_hash ~ '^sha256:[0-9a-f]{64}$'),
  lock_hash text CHECK (lock_hash ~ '^sha256:[0-9a-f]{64}$'),
  subject_id uuid NOT NULL,
  actor_chain jsonb NOT NULL,
  authority jsonb NOT NULL,
  recorded_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id),
  UNIQUE (tenant_id, manifest_hash, result_hash),
  FOREIGN KEY (tenant_id, lock_hash) REFERENCES mission_control.lock (tenant_id, hash),
  -- constraint 5: the four lists are JSON arrays, and actor_chain is not empty
  CHECK (
    jsonb_typeof(refusals) = 'array'
    AND jsonb_typeof(open_items) = 'array'
    AND jsonb_typeof(warnings) = 'array'
    AND CASE WHEN jsonb_typeof(actor_chain) = 'array' THEN jsonb_array_length(actor_chain) >= 1 ELSE false END
  ),
  -- constraint 1: outcome is passed exactly when lock_hash is not null
  CHECK ((outcome = 'passed') = (lock_hash IS NOT NULL)),
  -- constraint 2: passed has no refusals and no open items
  CHECK (outcome <> 'passed' OR (refusals = '[]'::jsonb AND open_items = '[]'::jsonb)),
  -- constraint 3: refused has one refusal or more
  CHECK (
    outcome <> 'refused'
    OR CASE WHEN jsonb_typeof(refusals) = 'array' THEN jsonb_array_length(refusals) >= 1 ELSE false END
  ),
  -- constraint 4: open has no refusal and one open item or more
  CHECK (
    outcome <> 'open'
    OR (refusals = '[]'::jsonb
        AND CASE WHEN jsonb_typeof(open_items) = 'array' THEN jsonb_array_length(open_items) >= 1 ELSE false END)
  )
);
CREATE INDEX check_result_manifest_recorded ON mission_control.check_result (tenant_id, manifest_hash, recorded_at DESC);
CREATE INDEX check_result_lock_workflow_recorded ON mission_control.check_result (tenant_id, lock_hash, workflow_id, recorded_at DESC)
  WHERE lock_hash IS NOT NULL;
