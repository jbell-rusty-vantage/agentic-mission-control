-- 04-launch, section 8, Table `principal`: one row for each principal: it joins an issuer and an issuer subject to a principal kind and an id, and it can be revoked and can expire.
CREATE TABLE mission_control.principal (
  id uuid NOT NULL,
  tenant_id uuid NOT NULL,
  kind text NOT NULL CHECK (kind IN ('person', 'agent', 'run', 'service')),
  issuer text NOT NULL CHECK (issuer <> ''),
  issuer_subject text NOT NULL CHECK (issuer_subject <> '' AND char_length(issuer_subject) <= 255),
  expires_at timestamptz,
  revoked_at timestamptz,
  revoked_by uuid REFERENCES mission_control.principal (id),
  written_by text NOT NULL CHECK (written_by IN ('installer', 'start_run')),
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id),
  UNIQUE (issuer, issuer_subject),
  CHECK ((revoked_by IS NULL) = (revoked_at IS NULL))
);
