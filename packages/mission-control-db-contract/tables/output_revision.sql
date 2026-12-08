-- 13-transfer-and-outputs, section 8: one immutable submission and its original 07 custody entry.
CREATE TABLE mission_control.output_revision (
  tenant_id uuid NOT NULL,
  revision_id uuid PRIMARY KEY REFERENCES mission_control.entry (id),
  run_id uuid NOT NULL,
  address text NOT NULL,
  attempt integer NOT NULL,
  output text NOT NULL,
  revision integer NOT NULL CHECK (revision > 0),
  hash text NOT NULL CHECK (hash ~ '^sha256:[0-9a-f]{64}$'),
  size bigint NOT NULL CHECK (size >= 0),
  media_type text NOT NULL,
  contract_hash text NOT NULL CHECK (contract_hash ~ '^sha256:[0-9a-f]{64}$'),
  checks jsonb NOT NULL CHECK (jsonb_typeof(checks) = 'array'),
  stated jsonb NOT NULL CHECK (jsonb_typeof(stated) = 'object'),
  UNIQUE (run_id, address, attempt, output, revision),
  FOREIGN KEY (run_id, address, attempt) REFERENCES mission_control.unit_attempt (run_id, address, attempt)
);
