-- 04-launch, section 8, Table `audit_row`: one row shape for every act: who it was for, who did it, what let it through, and what it did.
CREATE TABLE mission_control.audit_row (
  id uuid NOT NULL,
  tenant_id uuid NOT NULL,
  operation text NOT NULL CHECK (operation ~ '^[a-z][a-z0-9_]{0,39}$'),
  request_id text NOT NULL CHECK (request_id ~ '^[A-Za-z0-9._:-]{1,128}$'),
  subject_id uuid NOT NULL REFERENCES mission_control.principal (id),
  -- reading: "each names a principal row of the tenant of that kind" is write_audit_row's guard 2; the column holds the array
  actor_chain jsonb NOT NULL CHECK (jsonb_typeof(actor_chain) = 'array' AND jsonb_array_length(actor_chain) >= 1),
  authority jsonb NOT NULL CHECK (jsonb_typeof(authority) = 'object'),
  rule_id text,
  policy_version integer,
  -- reading: "the launch decision" names no foreign key; none is written
  decision_id uuid,
  -- reading: the outcomes are a closed set; later specifications widen the CHECK (10 adds secret_put, secret_archived, host_ceiling_set; 2.1.0 adds item_admitted)
  outcome text NOT NULL CHECK (outcome IN ('sealed', 'approved', 'declined', 'revoked', 'started', 'principal_revoked', 'item_put', 'item_retired', 'item_revoked', 'definitions_approved', 'secret_put', 'secret_archived', 'host_ceiling_set', 'item_admitted')),
  inputs jsonb NOT NULL CHECK (jsonb_typeof(inputs) = 'object'),
  -- reading: `{"text": <the outside user>, "evidence": <a hash>}`: an object whose text is a string and whose
  -- evidence matches the hash pattern
  on_behalf_of jsonb CHECK (
    on_behalf_of IS NULL
    OR (jsonb_typeof(on_behalf_of) = 'object'
        AND jsonb_typeof(on_behalf_of -> 'text') = 'string'
        AND jsonb_typeof(on_behalf_of -> 'evidence') = 'string'
        AND (on_behalf_of ->> 'evidence') ~ '^sha256:[0-9a-f]{64}$')
  ),
  at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id),
  UNIQUE (tenant_id, operation, request_id),
  CHECK ((policy_version IS NOT NULL) = (rule_id IS NOT NULL))
);
CREATE INDEX audit_row_subject_at ON mission_control.audit_row (tenant_id, subject_id, at DESC);
