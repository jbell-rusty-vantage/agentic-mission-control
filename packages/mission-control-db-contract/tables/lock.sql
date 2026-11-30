-- 03-manifest-and-compiler, section 8, Table `lock`: a lock is the exact versions and hashes of a draft or a recurrence.
CREATE TABLE mission_control.lock (
  tenant_id uuid NOT NULL,
  hash text NOT NULL CHECK (hash ~ '^sha256:[0-9a-f]{64}$'),
  entries jsonb NOT NULL CHECK (jsonb_typeof(entries) = 'object'),
  written_by text NOT NULL CHECK (written_by IN ('draft_check', 'unattended_start')),
  subject_id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, hash)
);
