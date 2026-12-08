-- One verified credential, scoped to the enrolled principal and installation.
CREATE TABLE mission_control.person_passkey (
  tenant_id uuid NOT NULL,
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  person uuid NOT NULL REFERENCES mission_control.principal(id),
  credential text NOT NULL UNIQUE,
  public_key text NOT NULL,
  counter bigint NOT NULL CHECK(counter>=0),
  created_at timestamptz NOT NULL DEFAULT now()
);
