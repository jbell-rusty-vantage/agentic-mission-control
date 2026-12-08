CREATE TABLE mission_control.person_challenge (
  tenant_id uuid NOT NULL,
  hash text PRIMARY KEY,
  person uuid NOT NULL REFERENCES mission_control.principal(id),
  purpose text NOT NULL,
  accepted boolean NOT NULL,
  used_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX person_challenge_failures ON mission_control.person_challenge(person,used_at) WHERE NOT accepted;
