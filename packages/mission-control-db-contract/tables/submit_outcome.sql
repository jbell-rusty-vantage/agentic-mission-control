-- 13-transfer-and-outputs, section 8: operation scope excludes the submitted output name.
CREATE TABLE mission_control.submit_outcome (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL,
  address text NOT NULL,
  attempt integer NOT NULL,
  session integer NOT NULL,
  sub text NOT NULL,
  operation_id text NOT NULL,
  argument_hash text NOT NULL CHECK (argument_hash ~ '^sha256:[0-9a-f]{64}$'),
  outcome text NOT NULL CHECK (outcome IN ('recorded','refused','cut_short','declined')),
  entry_id uuid NOT NULL UNIQUE REFERENCES mission_control.entry (id),
  revision_id uuid REFERENCES mission_control.output_revision (revision_id),
  CHECK ((outcome = 'recorded') = (revision_id IS NOT NULL)),
  PRIMARY KEY (run_id, address, attempt, session, sub, operation_id)
);
