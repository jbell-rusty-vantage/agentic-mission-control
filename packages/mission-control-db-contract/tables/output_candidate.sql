-- 13-transfer-and-outputs, section 8: immutable registration intent attached to a local revision.
CREATE TABLE mission_control.output_candidate (
  tenant_id uuid NOT NULL,
  revision_id uuid NOT NULL REFERENCES mission_control.output_revision (revision_id),
  target text NOT NULL,
  registration_key text NOT NULL UNIQUE,
  intent jsonb NOT NULL CHECK (jsonb_typeof(intent) = 'object'),
  state text NOT NULL CHECK (state IN ('pending','registered','refused','reconciling')),
  receipt jsonb,
  claim_id uuid,
  retry_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (revision_id, target)
);
