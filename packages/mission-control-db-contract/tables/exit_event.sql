-- 10-sandbox-and-environment, section 8, Table `exit_event`: one row for each request the exit refused and each request it added a key to (R-10-31).
CREATE TABLE mission_control.exit_event (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL,
  sandbox_id text NOT NULL,
  at timestamptz NOT NULL,
  host text NOT NULL CHECK (char_length(host) <= 253),
  outcome text NOT NULL CHECK (outcome IN ('keyed', 'host_not_granted', 'own_host', 'ceiling', 'private_address',
                                           'not_a_host', 'no_address', 'host_mismatch', 'port')),
  secrets text[] NOT NULL,
  fixture boolean NOT NULL DEFAULT false,
  CONSTRAINT exit_event_pkey PRIMARY KEY (id),
  FOREIGN KEY (tenant_id, sandbox_id) REFERENCES mission_control.sandbox (tenant_id, id),
  CHECK (outcome = 'keyed' OR cardinality(secrets) = 0)
);
CREATE INDEX exit_event_sandbox_idx ON mission_control.exit_event (tenant_id, sandbox_id, at);
