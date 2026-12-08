CREATE TABLE mission_control.person_enrolment (
  tenant_id uuid NOT NULL,
  token_hash text PRIMARY KEY,
  person uuid NOT NULL REFERENCES mission_control.principal(id),
  expires_at timestamptz NOT NULL,
  used boolean NOT NULL DEFAULT false
);
